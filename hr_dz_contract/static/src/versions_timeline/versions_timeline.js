/** Frise de la fiche employé : le « + » prépare un avenant, chaque période dit ce qui a changé. */
import { useSpecialDataNoCache, VersionsTimeline } from "@hr/components/versions_timeline/versions_timeline";
import { serializeDate } from "@web/core/l10n/dates";
import { patch } from "@web/core/utils/patch";

patch(VersionsTimeline.prototype, {
    setup() {
        super.setup();
        this.dzTimeline = useSpecialDataNoCache((orm, { record }) =>
            record.resId ? orm.call("hr.employee", "dz_timeline_info", [record.resId]) : {}
        );
    },

    get dzPlusTitle() {
        return this.dzTimeline.data.amend ? "Nouvel avenant" : "Nouvelle version de la fiche";
    },

    /** Le serveur décide, pour cet employé et cette date. Sinon, la période d'Odoo. */
    async createVersion(date) {
        const { record } = this.props;
        if (!(await record.save())) {
            return;
        }
        const action = await this.orm.call("hr.employee", "dz_timeline_amendment", [
            record.resId,
            serializeDate(date),
        ]);
        if (action) {
            return this.actionService.doAction(action);
        }
        return super.createVersion(date);
    },

    getAllItems() {
        const { dates = {}, changes = {}, references = {} } = this.dzTimeline?.data || {};
        return super.getAllItems().map((item) => ({
            ...item,
            label: [dates[item.value] || item.label, changes[item.value]].filter(Boolean).join(" · "),
            toolTip: [references[item.value], item.toolTip].filter(Boolean).join(" — "),
        }));
    },
});
