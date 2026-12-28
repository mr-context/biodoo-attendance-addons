"""Renuméroter : les pointeuses d'un nouveau client sont déjà remplies, chacune avec ses numéros.

La liste montre une ligne par personne, l'employé proposé et son nouveau numéro. Rien ne change
avant la validation. Ensuite chaque pointeuse copie l'empreinte sous le nouveau numéro, et n'efface
l'ancien qu'une fois la copie faite (zkteco_number_change)."""
from collections import defaultdict
from difflib import SequenceMatcher
from time import monotonic

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import groupby

from ..models.zkteco_device_user import name_key

TIME_BUDGET = 60        # secondes ; au-delà, le reste attend un second clic (le serveur coupe à 120)
CLOSE_NAME, SURE_LEAD = 0.75, 0.05     # ressemblance pour proposer, et avance sur le suivant


def likeness(key, name):
    """De 0 à 1. « ould s » (S.OULD) et « ould samir » : une initiale vaut le prénom."""
    initials, words = [w for w in key.split() if len(w) == 1], name.split()
    if initials:
        rest = [w for w in key.split() if len(w) > 1]
        if not rest or not set(rest) <= set(words):
            return 0
        for word in rest:
            words.remove(word)
        return 0.99 if all(any(w.startswith(i) for w in words) for i in initials) else 0
    matcher = SequenceMatcher(None, key, name)
    return matcher.ratio() if matcher.quick_ratio() >= CLOSE_NAME else 0


class ZktecoRenumberWizard(models.TransientModel):
    _name = 'zkteco.renumber.wizard'
    _description = 'Renuméroter les personnes des pointeuses'
    _transient_max_hours = 72

    company_id = fields.Many2one('res.company', string='Société', required=True, default=lambda self: self.env.company,
                                 domain="[('id', 'in', allowed_company_ids)]")
    mode = fields.Selection([
        ('all', 'Tout renuméroter'),
        ('duplicates', 'Seulement les doublons'),
    ], string='Quoi changer', required=True, default='all')
    number_range = fields.Char(related='company_id.zkteco_number_range', string='Numéros de la société')
    line_ids = fields.One2many('zkteco.renumber.line', 'wizard_id', string='Personnes')

    def action_prepare(self):
        self.ensure_one()
        if self.mode == 'all' and not self.number_range:
            raise UserError(_(
                "Dites d'abord par quoi commencent les numéros de %s : fiche de la société, onglet Pointeuses. "
                "Sans cela, choisissez « Seulement les doublons ».", self.company_id.name))
        self.line_ids.unlink()
        lines = self.line_ids.create(self._people())
        lines._plan()
        # Déjà rattachée, avec le bon numéro : rien à faire.
        lines.filtered(lambda line: line.match == 'known' and line.new_pin == line.old_pin).unlink()
        return self._open_lines()

    def _open_lines(self):
        return dict(self.env['ir.actions.act_window']._for_xml_id('zkteco_connector.action_zkteco_renumber_lines'),
                    name=_('Renuméroter — %s', self.company_id.name), domain=[('wizard_id', '=', self.id)])

    # ── Qui est sur les pointeuses ───────────────────────────────────

    def _people(self):
        """Une personne par ligne : même numéro et même nom sur plusieurs pointeuses, c'est elle."""
        users = self.env['zkteco.device.user'].search([
            ('company_id', '=', self.company_id.id), ('state', 'in', ('new', 'mapped')),
            ('device_id.device_kind', '=', 'ta')], order='id')
        users -= users._zkteco_renumbering()        # un ancien numéro qui s'efface
        known = users.filtered(lambda user: user.state == 'mapped' and user.employee_id)
        people = [{'user_ids': group, 'employee_id': employee, 'match': 'known'}
                  for employee, group in groupby(known, lambda user: user.employee_id)]
        if self.mode == 'all':      # ceux qui ne sont sur aucune pointeuse changent aussi
            people += [{'user_ids': [], 'employee_id': employee, 'match': 'known'}
                       for employee in self.env['hr.employee'].sudo().search([
                           ('company_id', '=', self.company_id.id), ('zkteco_pin', '!=', False),
                           ('id', 'not in', known.employee_id.ids)])]
        new = [{'user_ids': group} for _key, group in groupby(
            (users - known).sorted(lambda user: (not user.pin.isdigit(), len(user.pin), user.pin)),
            lambda user: (user.pin, name_key(user.name_on_device) or user.id))]
        self._propose(new)
        for person in people + new:
            group = self.env['zkteco.device.user'].concat(*person['user_ids'])
            employee = person.get('employee_id') or self.env['hr.employee']
            person.update(
                wizard_id=self.id, user_ids=[(6, 0, group.ids)], employee_id=employee.id,
                name_on_device=group[:1].name_on_device or (employee.name if not group else False),
                old_pin=employee.zkteco_pin if person.get('match') == 'known' else group[:1].pin)
        return people + new

    # ── Un numéro convient-il ? ──────────────────────────────────────

    def _facts(self, pins=None):
        """(numéros déjà pris dans Odoo, {numéro: fiches de pointeuse}), toutes sociétés, lus une fois."""
        Users = self.env['zkteco.device.user'].sudo()
        by_pin = defaultdict(Users.browse)
        for user in Users.search([('pin', 'in', list(pins))] if pins else []):
            by_pin[user.pin] |= user
        ignoring = self.env['hr.employee'].sudo().with_context(zkteco_ignore_user_ids=Users.search([]).ids)
        return ignoring._zkteco_pins_in_use(), by_pin

    def _usable(self, pin, employee, users, facts):
        """Ce numéro peut être celui de cette personne (`users` : ses fiches), sans gêner personne."""
        in_odoo, by_pin = facts
        employee, own = employee.sudo(), employee.sudo().zkteco_pin == pin
        if self.mode == 'all' and not self.company_id._zkteco_own_number(pin):
            return False
        if not own and (int(pin) in in_odoo if pin.isdecimal() else employee.search_count([('zkteco_pin', '=', pin)])):
            return False
        for user in by_pin[pin] - users:
            # Sur la même pointeuse, écrire ce numéro effacerait l'autre personne. Ailleurs, celle
            # qui n'est pas encore rattachée recevra le sien.
            if user.state != 'deleted' and user.device_id in users.device_id:
                return False
            if not own and user.state != 'new':
                return False
        return True

    # ── Quel employé ─────────────────────────────────────────────────

    def _propose(self, people):
        """L'employé du même nom ; à défaut le plus ressemblant, proposé une seule fois, et
        seulement si aucun autre ne lui ressemble autant."""
        employees = self.env['hr.employee'].sudo().search([('company_id', '=', self.company_id.id)])
        by_name = defaultdict(list)
        for employee in employees:
            by_name[name_key(employee.name)].append(employee)
        used = self.env['hr.employee']
        for person in people:
            user = person['user_ids'][0]
            found = by_name.get(name_key(user.name_on_device) or None, [])
            # Des homonymes : celui qui a déjà ce numéro, sinon au RH de choisir.
            found = found if len(found) == 1 else [e for e in found if e.zkteco_pin == user.pin]
            if found:
                person.update(employee_id=found[0], match='same')
                used |= found[0]
        left = {employee: name_key(employee.name) for employee in employees - used}
        pairs = []
        for index, person in enumerate(people):
            key = name_key(person['user_ids'][0].name_on_device)
            if key and 'match' not in person and key not in by_name:
                best = sorted(((likeness(key, name), employee.id) for employee, name in left.items()), reverse=True)[:2]
                if best and best[0][0] >= CLOSE_NAME and (len(best) < 2 or best[0][0] - best[1][0] > SURE_LEAD):
                    pairs.append((best[0][0], -index, best[0][1]))
        given = set()
        for _score, index, employee_id in sorted(pairs, reverse=True):
            if employee_id not in given:
                people[-index].update(employee_id=employees.browse(employee_id), match='close')
                given.add(employee_id)
        for person in people:
            person.setdefault('match', 'none')


class ZktecoRenumberLine(models.TransientModel):
    _name = 'zkteco.renumber.line'
    _description = 'Personne à renuméroter'
    _order = 'id'
    _transient_max_hours = 72

    wizard_id = fields.Many2one('zkteco.renumber.wizard', required=True, index=True, ondelete='cascade')
    company_id = fields.Many2one(related='wizard_id.company_id', string='Société')
    user_ids = fields.Many2many('zkteco.device.user', string='Fiches sur les pointeuses', readonly=True)
    device_names = fields.Char(string='Pointeuses', compute='_compute_device_names')
    name_on_device = fields.Char(string='Nom sur la pointeuse', readonly=True)
    old_pin = fields.Char(string='Ancien numéro', readonly=True)
    employee_id = fields.Many2one('hr.employee', string='Employé', domain="[('company_id', '=', company_id)]")
    match = fields.Selection([
        ('known', 'Déjà rattaché'),
        ('same', 'Même nom'),
        ('close', 'À vérifier'),
        ('chosen', 'Choisi'),
        ('none', 'Sans employé'),
    ], string='Proposition', readonly=True, default='none')
    new_pin = fields.Char(string='Nouveau numéro', readonly=True)
    pending_count = fields.Integer(string='Pointages en attente', compute='_compute_pending_count')

    @api.depends('user_ids')
    def _compute_device_names(self):
        for line in self:
            line.device_names = ', '.join(line.user_ids.device_id.mapped('display_name'))

    @api.depends('user_ids')
    def _compute_pending_count(self):
        for line in self:
            line.pending_count = sum(line.user_ids.mapped('pending_attlog_count'))

    def write(self, vals):
        if 'employee_id' not in vals:
            return super().write(vals)
        result = super().write(dict(vals, match='chosen' if vals['employee_id'] else 'none'))
        self._plan()
        return result

    # ── Quel numéro ──────────────────────────────────────────────────

    def _plan(self):
        """Le futur numéro de chaque ligne. Un employé qui a deux lignes n'en a qu'un."""
        if not self:
            return
        wizard, Employee = self.wizard_id, self.env['hr.employee'].sudo()
        others = wizard.line_ids - self
        taken = set(others.mapped('new_pin'))
        numbers = Employee._zkteco_free_numbers(wizard.company_id, {int(pin) for pin in taken if (pin or '').isdecimal()})
        facts = wizard._facts()
        for employee, group in groupby(self, lambda line: line.employee_id or line):
            lines = self.browse().concat(*group)
            employee = lines.employee_id
            same = others.filtered(lambda line, e=employee: e and line.employee_id == e)[:1].new_pin
            users = (lines.user_ids | employee.sudo()._zkteco_present_users()).sudo()
            candidates = [same, employee.sudo().zkteco_pin, *lines.user_ids.sorted('id').mapped('pin')]
            pin = next((pin for pin in candidates if pin and (pin == same or pin not in taken)
                        and wizard._usable(pin, employee, users, facts)), None)
            while not pin:
                pin = next(numbers)
                pin = pin if pin not in taken else None
            taken.add(pin)
            super(ZktecoRenumberLine, lines).write({'new_pin': pin})

    # ── Valider ──────────────────────────────────────────────────────

    def action_apply(self):
        """Rattache les personnes choisies et leur donne leur numéro."""
        return self._apply(self.filtered('employee_id'))

    def action_create_and_apply(self):
        """Pareil, et crée les employés qui manquent, avec le nom lu sur la pointeuse."""
        missing = self.filtered(lambda line: not line.employee_id and name_key(line.name_on_device))
        names = [name_key(line.name_on_device) for line in self.wizard_id.line_ids if line.user_ids]
        # Deux fois le même nom : la même personne ou un homonyme, au RH de le dire.
        for line in missing.filtered(lambda line: names.count(name_key(line.name_on_device)) == 1):
            line.employee_id = self.env['hr.employee'].sudo().create({
                'name': line.name_on_device, 'company_id': line.company_id.id, 'zkteco_pin': line.new_pin})
        return self._apply(self.filtered('employee_id'))

    def _apply(self, lines):
        wizard, skipped = self.wizard_id, self - lines
        if not lines:
            raise UserError(_("Choisissez d'abord l'employé de chaque ligne."))
        start, done = monotonic(), self.browse()
        planned = {line: line.new_pin for line in lines}
        facts = wizard._facts(planned.values())
        for employee, group in groupby(lines, lambda line: line.employee_id):
            if done and monotonic() - start > TIME_BUDGET:
                break
            group, employee = self.browse().concat(*group), employee.sudo()
            pins = {planned[line] for line in group}
            users = (group.user_ids | employee._zkteco_present_users()).sudo()
            if len(pins) > 1 or not wizard._usable(*pins, employee, users, facts):
                group._plan()       # un autre l'a pris depuis que la liste est ouverte
            if employee.zkteco_pin != group[0].new_pin:
                employee.zkteco_pin = group[0].new_pin      # suivi sur les pointeuses qui le connaissent
            for user in group.user_ids.filtered(lambda user: user.state == 'new'):
                if user.state == 'new':     # pas déjà rattachée avec la précédente
                    user._do_map(employee)
            done |= group
        count, left = len(done.employee_id), len(lines - done)
        done.unlink()
        message = _("%s personne(s) : les pointeuses copient empreintes et visages, puis effacent l'ancien numéro. "
                    "À suivre dans « Utilisateurs des pointeuses », filtre « Changement de numéro à finir ».", count)
        if left:
            message += '\n' + _("%s restent dans la liste : validez-les à leur tour.", left)
        if skipped:
            message += '\n' + _("Pas traités, il manque l'employé : %s.", ', '.join(
                line.name_on_device or _("n° %s, sans nom", line.old_pin) for line in skipped))
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': _('Renumérotation lancée'), 'message': message, 'sticky': bool(skipped or left),
                       'type': 'warning' if skipped or left else 'success',
                       'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}}}
