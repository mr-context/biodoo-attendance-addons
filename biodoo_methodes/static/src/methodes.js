/** @odoo-module **/
// Colonne des méthodes d'identification : une icône par méthode, pastille verte
// (acceptée par un terminal), orange (en attente ou refusée) ou grise ; au clic,
// l'enrôlement (une action → lancée, plusieurs → petit menu). Le détail en infobulle.

import { Component, useState, useRef, useExternalListener } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const ETATS = { green: "valable", orange: "à vérifier", grey: "indisponible" };

export class MethodesField extends Component {
    static template = "biodoo_methodes.Methodes";
    static props = { ...standardFieldProps, horizontal: { type: Boolean, optional: true } };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ menu: null });
        this.racine = useRef("racine");
        useExternalListener(window, "click", (ev) => {
            if (this.state.menu && !this.racine.el?.contains(ev.target)) {
                this.state.menu = null;
            }
        }, { capture: true });
    }

    get methodes() {
        return (this.props.record.data[this.props.name] || []).map((m) => ({
            ...m,
            actions: m.actions || [],
            titre: `${m.label} — ${ETATS[m.state] || m.state}${m.detail ? "\n" + m.detail : ""}`,
        }));
    }

    async lancer(m, a) {
        this.state.menu = null;
        const id = this.props.record.resId;
        if (!id) {
            return;
        }
        const res = await this.orm.call(this.props.record.resModel, "action_biodoo_methode", [[id], m.cle, a.id]);
        if (res) {
            await this.action.doAction(res, { onClose: () => this.props.record.load() });
        }
    }

    clic(m, ev) {
        ev.stopPropagation();
        ev.preventDefault();
        if (!m.actions.length) {
            return;
        }
        if (m.actions.length === 1) {
            this.lancer(m, m.actions[0]);
            return;
        }
        this.state.menu = this.state.menu === m.cle ? null : m.cle;
    }
}

registry.category("fields").add("biodoo_methodes", {
    component: MethodesField,
    supportedTypes: ["json"],
    extractProps: ({ options }) => ({ horizontal: Boolean(options.horizontal) }),
});
