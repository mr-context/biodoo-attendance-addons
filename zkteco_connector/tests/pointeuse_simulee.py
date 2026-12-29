"""Une pointeuse simulée : elle exécute les ordres d'Odoo et répond comme une vraie, par les
mêmes messages que le bridge. Les tests lisent ensuite ce qu'elle contient vraiment."""
from unittest.mock import patch

from ..models.zkteco_device import ZktecoDevice

ALGO_10 = '0:10:0:7:0:0:0:0:0:0'


def parse(cmd):
    """« ENROLL_USER PIN=5 NAME=Ali Ben » → (verbe, {PIN, NAME}) ; NAME va jusqu'au bout."""
    head, _sep, name = cmd.partition(' NAME=')
    verb, *parts = head.split()
    return verb, dict((part.split('=', 1) for part in parts if '=' in part), NAME=name)


class PointeuseSimulee:
    """`refuse` : rend une erreur aux gabarits reçus. `forget` : dit OK sans les garder.

    `like_v5l` : comme la SpeedFace-V5L (Ver 3.4.9), ne donne les empreintes qu'avec la personne,
    en `operlog` (ligne FP). `old_bridge` : l'ancien bridge ne demande pas la personne et écrit
    l'empreinte en BIODATA ; la V5L la garde et la renvoie en `biodata`, mais refuse le doigt.
    `answer_first` : Odoo lit sa réponse avant ses données. `dedup` : le bus écarte pendant deux
    minutes un message identique à un autre."""

    def __init__(self, env, serial, people=(), algo=ALGO_10, **vals):
        self.env, self.serial = env, serial
        self.people, self.queue = {}, []
        self.refuse = self.forget = self.like_v5l = self.old_bridge = self.answer_first = self.dedup = False
        self.unrecognized, self.delivered = set(), set()
        for pin, name, bio in people:
            self.people[pin] = {'name': name, 'card': '', 'bio': dict(bio), 'photo': ''}
        self.device = env['zkteco.device'].create({
            'serial_number': serial, 'custom_name': vals.pop('custom_name', serial), 'state': 'approved',
            'device_kind': 'ta', 'multi_bio_version': algo, **vals})
        self.handler = env['zkteco.ta.handler']

    def fingers(self, pin):
        """Les doigts qu'elle reconnaît sous ce numéro."""
        if pin not in self.people:
            return None
        return sorted(key for key in self.people[pin]['bio'] if (pin, *key) not in self.unrecognized)

    # ── ce qu'elle envoie ────────────────────────────────────────────

    def send_users(self):
        for pin, person in self.people.items():
            self.handler._process_userinfo('userinfo', {
                'SerialNumber': self.serial, 'PIN': pin, 'Name': person['name'], 'Card': person['card']})

    def send_bio(self, pin):
        for (kind, number, index), template in self.people.get(pin, {'bio': {}})['bio'].items():
            self.handler._process_biodata('biodata', {
                'SerialNumber': self.serial, 'PIN': pin, 'Type': kind, 'No': number, 'Index': index,
                'Template': template, 'Valid': True, 'Format': 0})

    def _deliver(self, method, payload):
        """Un message du bus ; identique à un autre, il n'arrive pas si `dedup`."""
        if self.dedup and (method, repr(payload)) in self.delivered:
            return
        self.delivered.add((method, repr(payload)))
        getattr(self.handler, method)('sujet', payload)

    def send_person(self, pin):
        """La personne avec ses empreintes ; rien du tout si elle n'a pas ce numéro."""
        person = self.people.get(pin)
        if not person:
            return
        self._deliver('_process_userinfo', {
            'SerialNumber': self.serial, 'PIN': pin, 'Name': person['name'], 'Card': person['card']})
        for (kind, number, index), template in person['bio'].items():
            if (pin, kind, number, index) in self.unrecognized or kind != 1:
                self._deliver('_process_biodata', {
                    'SerialNumber': self.serial, 'PIN': pin, 'Type': kind, 'No': number, 'Index': index,
                    'Template': template, 'Valid': True, 'Format': 0})
            else:
                self._deliver('_process_operlog', {'SerialNumber': self.serial, 'Type': 'FP', 'Fields': {
                    'pin': pin, 'fid': str(number), 'tmp': template, 'valid': '1'}})

    def reread(self, pin):
        if self.like_v5l:
            self.send_person(pin)
        else:
            self.send_bio(pin)

    def announce(self):
        """Sa fiche d'identité, avec le nombre de personnes qu'elle contient."""
        self.handler._process_device_event('device', {'SerialNumber': self.serial, 'UserCount': len(self.people)})

    def confirm_users(self, code=0):
        """Sa réponse à la demande de liste du bridge. Elle peut partir avant la fin de la liste."""
        self.handler._process_cmdresult('cmdresult', {
            'SerialNumber': self.serial, 'ReturnCode': code, 'QueuedCommand': 'DATA QUERY USERINFO'})

    def connect(self):
        """À l'approbation, le bridge demande les utilisateurs puis les gabarits."""
        self.send_users()
        self.confirm_users()
        for pin in list(self.people):
            self.reread(pin)

    def punch(self, pin, when, status=255):
        self.handler._process_attendance('attendance', {
            'SerialNumber': self.serial, 'UserID': pin, 'Timestamp': when, 'Status': status, 'VerifyMode': '1'})

    # ── ce qu'elle exécute ───────────────────────────────────────────

    def _answer(self, log, wire, code=0):
        self.handler._process_cmdresult('cmdresult', {
            'SerialNumber': self.serial, 'ReturnCode': code, 'QueuedCommand': wire, 'ClientCmdUUID': log.cmd_uuid})

    def run(self, steps=None):
        """Exécute les ordres en attente (`steps` : au plus), ceux que ses réponses déclenchent compris."""
        while self.queue and steps != 0:
            steps = None if steps is None else steps - 1
            cmd, log = self.queue.pop(0)
            verb, args = parse(cmd)
            pin, wire, code = args.get('PIN'), cmd[:80], 0
            if verb == 'ENROLL_USER':
                person = self.people.setdefault(pin, {'name': '', 'card': '', 'bio': {}, 'photo': ''})
                person.update(name=args['NAME'], card=args.get('CARD', ''))
            elif verb == 'SYNC_BIODATA':
                if self.refuse or pin not in self.people:
                    code = -1002
                elif not self.forget:
                    key = int(args['TYPE']), int(args['NO']), int(args['INDEX'])
                    self.people[pin]['bio'][key] = args['TMP']
                    if self.like_v5l and self.old_bridge and key[0] == 1:
                        self.unrecognized.add((pin, *key))
                    else:
                        self.unrecognized.discard((pin, *key))
            elif verb == 'QUERY_BIODATA':
                if self.answer_first:
                    self._answer(log, wire)
                    self.reread(pin)
                    continue
                if not (self.like_v5l and self.old_bridge):
                    self.reread(pin)
            elif verb == 'QUERY_USERS':
                self.send_users()
            elif verb == 'DELETE_USER':
                self.people.pop(pin, None)
                wire = 'DATA DELETE USERINFO PIN=%s' % pin
            self._answer(log, wire, code)


class AvecPointeuses:
    """À mêler à un TransactionCase : les ordres vont aux pointeuses simulées."""

    def setUp(self):
        super().setUp()
        self.machines, self.sent = {}, []
        send = ZktecoDevice._send_command

        def record(device, cmd, soft=False):
            send(device, cmd, soft=True)    # journalisée ; pas de bridge
            log = self.env['zkteco.device.cmd.log'].search([('device_id', '=', device.id)], order='id desc', limit=1)
            self.sent.append((device.custom_name, cmd))
            if device.serial_number in self.machines:
                self.machines[device.serial_number].queue.append((cmd, log))
        self.startPatcher(patch.object(ZktecoDevice, '_send_command', record))
        self.startPatcher(patch('odoo.addons.core_nats.services.nats_service.get_service', lambda: None))

    def machine(self, serial, people=(), **vals):
        machine = self.machines[serial] = PointeuseSimulee(self.env, serial, people, **vals)
        return machine

    def orders(self, *verbs):
        return [cmd for _name, cmd in self.sent if not verbs or cmd.split()[0] in verbs]
