/** @odoo-module **/

// Tout est servi par Odoo : enregistrer un visage et pointer marchent sans Internet.
// Le moteur est celui de zkteco_connector ; seul le modèle des points du visage est ici.
const ENGINE = "/zkteco_connector/static/lib/mediapipe";
const MODEL = "/hr_face_attendance/static/lib/mediapipe/face_landmarker.task";

/** Détection des points du visage dans le flux de la caméra. */
export async function loadFaceLandmarker(options = {}) {
    const { FaceLandmarker, FilesetResolver } = await import(`${ENGINE}/vision_bundle.js`);
    return FaceLandmarker.createFromOptions(await FilesetResolver.forVisionTasks(`${ENGINE}/wasm`), {
        baseOptions: { modelAssetPath: MODEL, delegate: "CPU" },
        runningMode: "VIDEO",
        numFaces: 1,
        outputFaceBlendshapes: false,
        ...options,
    });
}
