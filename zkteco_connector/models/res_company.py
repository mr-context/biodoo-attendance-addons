"""Les numéros d'une société sur les pointeuses : 10001, 10002… pour l'une, 20001… pour l'autre.

La pointeuse n'accepte que des chiffres : le préfixe en est un aussi. Une société sans préfixe
continue comme avant, sans jamais entrer dans les numéros des autres."""
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = 'res.company'

    zkteco_number_prefix = fields.Char(
        string='Les numéros commencent par',
        help="Un ou plusieurs chiffres, sans 0 au début : la pointeuse n'accepte ni lettre ni tiret. "
             "Donnez un chiffre différent à chaque société : 1 pour la première, 2 pour la deuxième. "
             "Vide : biodoo donne le numéro libre suivant.")
    zkteco_number_length = fields.Integer(
        string='Nombre de chiffres', default=5,
        help="5 chiffres conviennent presque toujours : 9 999 personnes par société, et un numéro "
             "encore facile à taper sur la pointeuse.")
    zkteco_number_range = fields.Char(string='Numéros de la société', compute='_compute_zkteco_number_range')

    @api.depends('zkteco_number_prefix', 'zkteco_number_length')
    def _compute_zkteco_number_range(self):
        for company in self:
            block = company._zkteco_number_block()
            company.zkteco_number_range = block and _(
                "De %(first)s à %(last)s", first=block[1], last=block[-1])

    def _zkteco_number_block(self):
        """range(71000, 72000) pour « 71 » sur 5 chiffres ; None sans préfixe valable."""
        prefix, length = self.zkteco_number_prefix or '', self.zkteco_number_length
        if not (prefix.isascii() and prefix.isdigit()) or prefix[0] == '0' or not len(prefix) < length <= 9:
            return None
        size = 10 ** (length - len(prefix))
        return range(int(prefix) * size, (int(prefix) + 1) * size)

    @api.model
    def _zkteco_reserved_blocks(self):
        """{société: ses numéros}, pour celles qui ont un préfixe, de toute la base."""
        companies = self.sudo().with_context(active_test=False).search([('zkteco_number_prefix', '!=', False)])
        return {company: company._zkteco_number_block() for company in companies if company._zkteco_number_block()}

    def _zkteco_own_number(self, pin):
        """Ce numéro est de la société (toujours vrai pour une société sans préfixe)."""
        block = self.sudo()._zkteco_number_block()
        return not block or (pin.isascii() and pin.isdigit() and pin[0] != '0' and int(pin) in block[1:])

    @api.constrains('zkteco_number_prefix', 'zkteco_number_length')
    def _check_zkteco_numbers(self):
        blocks = self._zkteco_reserved_blocks()
        ceiling = self.env['hr.employee']._zkteco_pin_upper_bound()
        for company in self.filtered('zkteco_number_prefix'):
            block = company._zkteco_number_block()
            if not block:
                raise ValidationError(_(
                    "%(company)s : les numéros commencent par des chiffres, sans 0 au début, et comptent "
                    "9 chiffres au plus, début compris. Exemple : 1, sur 5 chiffres.", company=company.name))
            if ceiling is not None and block.stop > ceiling:
                raise ValidationError(_(
                    "%(company)s : les numéros à partir de %(ceiling)s sont réservés aux tickets du contrôle "
                    "d'accès. Prenez moins de chiffres.", company=company.name, ceiling=ceiling))
            for other, taken in blocks.items():
                if other != company and block.start < taken.stop and taken.start < block.stop:
                    raise ValidationError(_(
                        "%(company)s : ces numéros sont déjà ceux de %(other)s (%(range)s). "
                        "Prenez un autre chiffre.",
                        company=company.name, other=other.name, range=other.zkteco_number_range))
