"""D21 : enregistrer un visage et pointer sans Internet. Pendant les tests, Odoo coupe
au navigateur tout ce qui n'est pas le serveur local."""
import base64
import os
from importlib.util import find_spec

from odoo.tests import tagged
from odoo.tests.common import ChromeBrowser

from .test_face_portal import FacePortalCase

# Une caméra simulée filme un visage de la photo d'essai livrée avec insightface.
CAMERA = """
    // MediaPipe écrit ses informations dans la console d'erreur.
    const error = console.error.bind(console);
    console.error = (...args) => (String(args[0]).startsWith('INFO:') ? console.info : error)(...args);
    const photo = new Image();
    photo.src = "data:image/jpeg;base64,%s";
    const film = document.createElement('canvas');
    film.width = 640;
    film.height = 480;
    setInterval(() => film.getContext('2d').drawImage(photo, 368, 220, 320, 240, 0, 0, 640, 480), 40);
    navigator.mediaDevices.getUserMedia = async () => film.captureStream(25);
    const until = async (find, what) => {
        for (const t0 = Date.now(); Date.now() - t0 < 20000;) {
            const failure = document.querySelector('#face_result.alert-danger, .fea-error');
            if (failure && failure.textContent.trim() && !failure.dataset.old) throw new Error(failure.textContent.trim());
            const found = find();
            if (found) return found;
            await new Promise((resolve) => setTimeout(resolve, 100));
        }
        throw new Error('introuvable : ' + what);
    };
"""


@tagged('post_install', '-at_install', 'dz_face')
class TestSansInternet(FacePortalCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        package = find_spec('insightface')
        photo = package and os.path.join(os.path.dirname(package.origin), 'data', 'images', 't1.jpg')
        if not photo or not os.path.exists(photo):
            cls.skipTest(cls, "photo d'essai d'insightface absente")
        with open(photo, 'rb') as file:
            cls.camera = CAMERA % base64.b64encode(file.read()).decode()
        cls.outside = []

    def setUp(self):
        super().setUp()
        # La détection a besoin de WebGL, qu'Odoo coupe au navigateur de test : rendu logiciel.
        spawn = ChromeBrowser._spawn_chrome
        self.patch(ChromeBrowser, '_spawn_chrome', lambda browser, cmd: spawn(
            browser, [arg for arg in cmd if arg != '--disable-gpu'][:-1]
            + ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', cmd[-1]]))

    def fetch_proxy(self, url):
        self.outside.append(url)
        return super().fetch_proxy(url)

    def _run(self, url, script, ready, login):
        self.outside.clear()
        self.browser_js(url, '(async () => {%s %s console.log("test successful");})()'
                             '.catch((e) => console.error(e.message));' % (self.camera, script),
                        ready=ready, login=login, timeout=60)
        self.assertFalse([u for u in self.outside if 'fonts.g' not in u], 'rien ne vient d’Internet')

    def test_pointer(self):
        self.env.company.face_geofence_enabled = False
        self._run('/my/attendance', """
            const before = document.querySelector('#face_result');
            before.dataset.old = '1';      // pas de caméra au chargement de la page
            document.querySelector('#face_retry_btn button').click();
            await new Promise((resolve) => setTimeout(resolve, 300));
            delete before.dataset.old;
            before.className = 'alert d-none';
            await until(() => document.querySelector('#face_result.alert-success'), 'le pointage enregistré');
        """, "!!document.querySelector('#face_retry_btn button')", 'portail_visage')
        self.assertEqual(self.employee.attendance_ids.in_mode, 'face')

    def test_enregistrer_un_visage(self):
        self._run('/odoo/employees/%d' % self.employee.id, """
            odoo.__WOWL_DEBUG__.root.env.services.action.doAction({
                type: 'ir.actions.act_window', res_model: 'face.enrollment.wizard', views: [[false, 'form']],
                target: 'new', context: {default_employee_id: %d}});
            (await until(() => document.querySelector('.modal button[name=action_start_capture]'), 'Lancer la caméra')).click();
            await until(() => document.querySelector('.modal .fea-dot.done'), 'la première photo');
        """ % self.employee.id, "!!(window.odoo && odoo.__WOWL_DEBUG__ && document.querySelector('.o_form_view'))", 'admin')
