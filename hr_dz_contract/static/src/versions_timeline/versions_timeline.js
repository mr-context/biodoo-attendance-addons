/** Frise de la fiche employé : le « + » prépare un avenant, chaque période dit ce qui a changé. */
import { onWillUpdateProps, useComponent, useState } from "@odoo/owl";
import { VersionsTimeline } from "@hr/components/versions_timeline/versions_timeline";
import { serializeDate } from "@web/core/l10n/dates";
import { patch } from "@web/core/utils/patch";
import { useRecordObserver } from "@web/model/relational_model/utils";

/** Relit à chaque fiche affichée, sans mémoire. Odoo avait la même fonction et l'a retirée en
 * 2026 : la fiche employé ne s'ouvrait plus du tout. */
function useFreshData(loadFn) {
    const component = useComponent();
    const orm = component.env.services.orm;
    const result = useState({ data: {} });
    const load = async (record) => {
        result.data = await loadFn(orm, record);
    };
    useRecordObserver((record) => load(record));
    onWillUpdateProps(async (props) => {
        // L'observateur n'est pas rappelé quand la fiche reste la même.
        if (props.record.id === component.props.record.id) {
            await load(props.record);
        }
    });
    return result;
}

patch(VersionsTimeline.prototype, {
    setup() {
        super.setup();
        this.dzTimeline = useFreshData((orm, record) =>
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
