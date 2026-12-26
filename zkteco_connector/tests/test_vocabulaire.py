# -*- coding: utf-8 -*-
"""L'utilisateur lit « pointeuse », « terminal » et « créneau », jamais « device » ni
« slot » (docs/glossaire.md ; défauts D3, D4 et D5 du 26/12/2026).

`outils/verifier_code.py` relit les textes écrits dans le code. Ici on relit ce
qu'Odoo affiche vraiment : un champ sans libellé reçoit un nom anglais fabriqué
à partir de son nom technique, qu'aucune relecture du code ne montre."""
import re
from unittest.mock import patch

from lxml import etree

from odoo.tests import TransactionCase, tagged

ANGLAIS = re.compile(r'(?<![\w./-])(devices?|slots?|templates?|enrollments?|sas)(?![\w/-]|\.\w)', re.I)
ATTRIBUTS = ('string', 'title', 'confirm', 'placeholder', 'help', 'alt', 'aria-label')
SERVICE = 'odoo.addons.core_nats.services.nats_service.get_service'


class _FauxBus:
    """Bus NATS qui accepte tout, sans rien envoyer."""
    is_running = True

    def publish_js_sync(self, subject, payload, timeout=5.0):
        return True


@tagged('post_install', '-at_install', 'zkteco_vocabulaire')
class TestVocabulaire(TransactionCase):

    def _du_module(self, model):
        ids = self.env['ir.model.data'].search([
            ('module', '=', 'zkteco_connector'), ('model', '=', model)]).mapped('res_id')
        return self.env[model].with_context(active_test=False).browse(ids).exists()

    def _refuser(self, textes):
        """textes : [(où, texte)]"""
        fautes = ['%s : %s' % (where, text) for where, text in textes if text and ANGLAIS.search(text)]
        self.assertFalse(fautes, '\n' + '\n'.join(fautes))

    # ── D3 : ni « device » ni « slot » ───────────────────────────────

    def test_libelles_aides_et_choix_des_champs(self):
        textes = []
        for field in self._du_module('ir.model.fields'):
            if field.model not in self.env or field.name not in self.env[field.model]._fields:
                continue
            info = self.env[field.model]._fields[field.name].get_description(
                self.env, ['string', 'help', 'selection'])
            where = '%s.%s' % (field.model, field.name)
            textes += [(where, info.get('string')), (where, info.get('help'))]
            textes += [(where, str(label)) for _value, label in info.get('selection') or []]
        self.assertGreater(len(textes), 200)
        self._refuser(textes)

    def test_noms_des_modeles_actions_menus_et_taches(self):
        self._refuser([(record.display_name, record.name)
                       for model in ('ir.model', 'ir.actions.act_window', 'ir.ui.menu', 'ir.cron', 'res.groups')
                       for record in self._du_module(model)])

    def test_textes_des_vues(self):
        textes = []
        for view in self._du_module('ir.ui.view'):
            for node in etree.fromstring(view.arch_db).iter(etree.Element):
                textes += [(view.name, node.get(name)) for name in ATTRIBUTS]
                textes += [(view.name, ' '.join((text or '').split())) for text in (node.text, node.tail)]
        self.assertGreater(len(textes), 200)
        self._refuser(textes)

    # ── D3 : le bon mot selon l'appareil ─────────────────────────────

    def _appareils(self):
        Device = self.env['zkteco.device']
        return (Device.create({'serial_number': 'VOCTA0001', 'device_kind': 'ta', 'mac_address': '00:17:61:00:00:01'}),
                Device.create({'serial_number': 'VOCAC0001', 'device_kind': 'ac', 'mac_address': '00:17:61:00:00:02'}))

    def test_fenetre_d_approbation(self):
        pointeuse, terminal = self._appareils()
        self.assertEqual(pointeuse.action_open_approve_wizard()['name'], 'Approuver la pointeuse')
        self.assertEqual(terminal.action_open_approve_wizard()['name'], 'Approuver le terminal')

    def test_message_d_approbation(self):
        for device, title, start in zip(self._appareils(), ('Pointeuse approuvée', 'Terminal approuvé'),
                                        ('La pointeuse VOCTA0001 est approuvée', 'Le terminal VOCAC0001 est approuvé')):
            wizard = self.env['zkteco.approve.wizard'].create({'device_id': device.id})
            with patch(SERVICE, return_value=_FauxBus()):
                params = wizard.action_approve()['params']
            self.assertEqual(params['title'], title)
            self.assertTrue(params['message'].startswith(start), params['message'])
            self.assertIn('créneau de licence', params['message'])
            self.assertEqual(device.state, 'approved')

    def test_message_de_rejet(self):
        pointeuse, terminal = self._appareils()
        self.assertEqual(pointeuse.action_reject()['params']['title'], 'Pointeuse rejetée')
        self.assertEqual(terminal.action_reject()['params']['title'], 'Terminal rejeté')

    # ── D4 : colonnes des pointages bruts ────────────────────────────

    def test_colonnes_des_pointages_bruts(self):
        view = self.env['zkteco.device.attlog'].get_view(
            self.env.ref('zkteco_connector.view_zkteco_attlog_list').id, 'list')
        labels = self.env['zkteco.device.attlog'].fields_get(attributes=['string'])
        columns = {node.get('name'): node.get('string') or labels[node.get('name')]['string']
                   for node in etree.fromstring(view['arch']).iter('field')}
        for name, label in {'timestamp': 'Date et heure', 'employee_id': 'Employé', 'pin': 'PIN',
                            'device_id': 'Pointeuse', 'state': 'État'}.items():
            self.assertEqual(columns[name], label)

    def test_aide_quand_personne_n_est_a_rattacher(self):
        """D25 : grille blanche, sans un mot."""
        action = self.env.ref('zkteco_connector.action_zkteco_device_user_pending')
        self.assertIn('Personne à rattacher', action.help or '')

    # ── D5 : « Pointeuses à approuver » vide ─────────────────────────

    def test_aide_quand_aucune_pointeuse_n_attend(self):
        action = self.env.ref('zkteco_connector.action_zkteco_device_pending')
        self.assertIn('Aucune pointeuse en attente', action.help or '')
