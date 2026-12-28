/** @odoo-module **/
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

const REFRESH_MS = 10000;
const FOOTBALL_SECONDS = 600;
const ALARM_SECONDS = 5;
const FIRED_KEY = "grass_fired_alarms";

export class GrassCourtPanel extends Component {
    static template = "grass_management.CourtPanel";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({ data: null, tick: 0, dialog: null, busy: false });
        this.fetchedAt = performance.now();
        this.destroyed = false;
        onWillStart(() => this.load());
        // El servidor entrega los tiempos; el navegador solo los anima entre refrescos.
        this.refresher = setInterval(() => this.load(), REFRESH_MS);
        this.ticker = setInterval(() => { this.state.tick++; this.checkAlarms(); }, 1000);
        this.audio = null;
        this.oscillator = null;
        this.sound = useState({ on: false, ringing: "" });
        try {
            this.fired = new Set(JSON.parse(localStorage.getItem(FIRED_KEY)) || []);
        } catch {
            this.fired = new Set();
        }
        onWillUnmount(() => {
            this.destroyed = true;
            clearInterval(this.refresher);
            clearInterval(this.ticker);
            this.silence();
            this.audio?.close();
        });
    }

    async load() {
        const data = await this.orm.call("grass.session", "get_panel_data", []);
        if (this.destroyed) {
            return;
        }
        this.fetchedAt = performance.now();
        this.state.data = data;
    }

    // ---- tiempos en vivo -------------------------------------------------
    get delta() {
        void this.state.tick; // suscribe el render al reloj de 1 s
        return (performance.now() - this.fetchedAt) / 1000;
    }

    remaining(court) {
        return court.remaining_seconds - (court.clock_running ? this.delta : 0);
    }

    elapsed(court) {
        return court.elapsed_seconds + (court.clock_running ? this.delta : 0);
    }

    fmt(seconds) {
        const sign = seconds < 0 ? "+" : "";
        const total = Math.floor(Math.abs(seconds));
        const h = Math.floor(total / 3600);
        const m = Math.floor((total % 3600) / 60);
        const s = total % 60;
        const pad = (n) => String(n).padStart(2, "0");
        return `${sign}${h ? h + ":" : ""}${pad(m)}:${pad(s)}`;
    }

    visualState(court) {
        if (court.state === "maintenance" || court.state === "inactive") {
            return "maintenance";
        }
        if (court.session_id) {
            const remaining = this.remaining(court);
            if (court.clock_running && remaining <= 0) {
                return "time_up";
            }
            if (court.session_state === "paused") {
                return "paused";
            }
            if (remaining <= this.state.data.alert_minutes * 60) {
                return "warning";
            }
            return "playing";
        }
        return court.next && court.state === "reserved" ? "reserved" : "available";
    }

    cardClass(court) {
        return `o_grass_card o_grass_card_${this.visualState(court)}`;
    }

    badgeText(court) {
        return {
            maintenance: court.state === "inactive" ? "Inactiva" : "Mantenimiento",
            time_up: "Tiempo finalizado",
            paused: "En pausa",
            warning: "Por finalizar",
            playing: "En juego",
            reserved: "Reservada",
            available: "Disponible",
        }[this.visualState(court)];
    }

    // ---- alarmas ---------------------------------------------------------
    async enableSound() {
        this.audio = this.audio || new AudioContext();
        await this.audio.resume();
        this.sound.on = this.audio.state === "running";
    }

    async testAlarm() {
        await this.enableSound();
        this.ring("Prueba");
    }

    silence() {
        if (this.oscillators) {
            this.oscillators.forEach((osc) => {
                try { osc.stop(); } catch { /* ya detenido */ }
            });
            this.oscillators = [];
        }
        this.oscillator?.stop();
        this.oscillator = null;
        clearTimeout(this.ringTimer);
        if (this.sound) {
            this.sound.ringing = "";
        }
    }

    ring(label) {
        const names = this.sound.ringing ? `${this.sound.ringing}, ${label}` : label;
        this.silence();
        this.sound.ringing = names;
        this.ringTimer = setTimeout(() => this.silence(), ALARM_SECONDS * 1000);
        if (!this.sound.on) {
            return;
        }
        // Tono de timbre clásico (ding-dong armónico con decaimiento exponencial)
        const now = this.audio.currentTime;
        this.oscillators = [];
        const playBellNote = (freq, startOffset, duration) => {
            const harmonics = [
                { mult: 1.0, vol: 0.35 },
                { mult: 2.0, vol: 0.12 },
                { mult: 3.0, vol: 0.05 },
            ];
            harmonics.forEach(({ mult, vol }) => {
                const osc = this.audio.createOscillator();
                const gain = this.audio.createGain();
                osc.type = "sine";
                osc.frequency.setValueAtTime(freq * mult, now + startOffset);
                gain.gain.setValueAtTime(0.001, now + startOffset);
                gain.gain.linearRampToValueAtTime(vol, now + startOffset + 0.015);
                gain.gain.exponentialRampToValueAtTime(0.001, now + startOffset + duration);
                osc.connect(gain).connect(this.audio.destination);
                osc.start(now + startOffset);
                osc.stop(now + startOffset + duration + 0.05);
                this.oscillators.push(osc);
            });
        };
        // Repite el patrón "ding-dong" (Mi5 -> Do5) cada 1.8 segundos
        playBellNote(659.25, 0.0, 1.1);
        playBellNote(523.25, 0.55, 1.4);
        playBellNote(659.25, 2.0, 1.1);
        playBellNote(523.25, 2.55, 1.4);
    }

    checkAlarms() {
        for (const court of this.state.data?.courts || []) {
            if (!court.session_id || !court.clock_running) {
                continue;
            }
            const played = this.elapsed(court);
            const keys = [];
            const mark = Math.floor(played / FOOTBALL_SECONDS);
            // Solo suena si la marca pasó hace menos de un minuto.
            if (court.game_mode === "football" && mark > 0 && played % FOOTBALL_SECONDS < 60) {
                keys.push(`${court.session_id}:m${mark}`);
            }
            const left = this.remaining(court);
            if (left <= 0 && left > -60) {
                keys.push(`${court.session_id}:end${Math.round((played + left) / 60)}`);
            }
            const fresh = keys.filter((key) => !this.fired.has(key));
            if (fresh.length) {
                fresh.forEach((key) => this.fired.add(key));
                try {
                    localStorage.setItem(FIRED_KEY, JSON.stringify([...this.fired].slice(-200)));
                } catch {
                    // sin almacenamiento: la marca queda solo en memoria
                }
                this.ring(court.name);
            }
        }
    }

    nextAlarm(court) {
        const left = Math.max(this.remaining(court), 0);
        if (court.game_mode !== "football") {
            return left;
        }
        return Math.min(left, FOOTBALL_SECONDS - (this.elapsed(court) % FOOTBALL_SECONDS));
    }

    // ---- acciones --------------------------------------------------------
    async run(callback) {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            return await callback();
        } finally {
            this.state.busy = false;
            await this.load();
        }
    }

    startGame(court) {
        this.enableSound();
        return this.run(() =>
            this.orm.call("grass.session", "action_start_game", [court.next.reservation_id])
        );
    }

    pause(court) {
        return this.run(() => this.orm.call("grass.session", "action_pause", [[court.session_id]]));
    }

    resume(court) {
        return this.run(() => this.orm.call("grass.session", "action_resume", [[court.session_id]]));
    }

    async openCash() {
        const action = await this.orm.call("grass.cash.session", "action_open_cash", []);
        await this.action.doAction(action);
    }

    async collect(reservationId) {
        const action = await this.orm.call("grass.reservation", "action_register_payment", [
            [reservationId],
        ]);
        await this.action.doAction(action, { onClose: () => this.load() });
    }

    newReservation(court) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "grass.reservation",
            views: [[false, "form"]],
            target: "current",
            context: {
                default_court_id: court.id,
                default_start_datetime: this.state.data.default_start,
                default_duration_minutes: 60,
            },
        });
    }

    openReservation(court) {
        const id = court.reservation_id || (court.next && court.next.reservation_id);
        if (id) {
            this.action.doAction({
                type: "ir.actions.act_window",
                res_model: "grass.reservation",
                res_id: id,
                views: [[false, "form"]],
                target: "current",
            });
        }
    }

    // ---- diálogos --------------------------------------------------------
    closeDialog() {
        this.state.dialog = null;
    }

    noop() {}

    openAddTime(court) {
        this.state.dialog = { type: "add_time", court, minutes: 30, price: "" };
        this.quote();
    }

    async setAddMinutes(minutes) {
        this.state.dialog.minutes = minutes;
        await this.quote();
    }

    async onMinutesInput(ev) {
        this.state.dialog.minutes = parseInt(ev.target.value, 10) || 0;
        await this.quote();
    }

    async quote() {
        const dialog = this.state.dialog;
        if (!dialog || dialog.type !== "add_time") {
            return;
        }
        const requested = dialog.minutes;
        const result = await this.orm.call("grass.session", "quote_extra", [
            dialog.court.session_id,
            requested,
        ]);
        if (this.state.dialog === dialog && dialog.minutes === requested) {
            dialog.price = result.minutes ? `${result.minutes} min → ${result.amount_label}` : "";
        }
    }

    async confirmAddTime() {
        const dialog = this.state.dialog;
        const result = await this.run(() =>
            this.orm.call("grass.session", "action_add_time", [[dialog.court.session_id], dialog.minutes])
        );
        this.closeDialog();
        if (result) {
            this.notification.add(`Se agregaron ${result.minutes} min (${result.amount_label}).`, {
                type: "success",
            });
            if (result.warning) {
                this.notification.add(result.warning, { type: "warning", sticky: true });
            }
        }
    }

    openExtension(court) {
        this.state.dialog = { type: "extension", court, minutes: 5, note: "" };
    }

    onNoteInput(ev) {
        this.state.dialog.note = ev.target.value;
    }

    onExtensionMinutes(ev) {
        this.state.dialog.minutes = parseInt(ev.target.value, 10) || 0;
    }

    async confirmExtension() {
        const dialog = this.state.dialog;
        const result = await this.run(() =>
            this.orm.call("grass.session", "action_register_extension", [
                [dialog.court.session_id],
                dialog.minutes,
                dialog.note,
            ])
        );
        this.closeDialog();
        if (result) {
            this.notification.add(`Prórroga de ${result.minutes} min registrada.`, { type: "success" });
            if (result.warning) {
                this.notification.add(result.warning, { type: "warning", sticky: true });
            }
        }
    }

    openFinish(court) {
        this.state.dialog = { type: "finish", court };
    }

    async confirmFinish() {
        const dialog = this.state.dialog;
        const result = await this.run(() =>
            this.orm.call("grass.session", "action_finish", [[dialog.court.session_id]])
        );
        this.closeDialog();
        if (result) {
            this.notification.add(
                `Juego finalizado: ${result.played_minutes} min jugados. Total ${result.amount_total_label}, saldo ${result.balance_label}.`,
                { type: "success", sticky: true }
            );
            if (this.state.data.perms.money && result.balance > 0) {
                await this.collect(result.reservation_id);
            }
        }
    }
}

registry.category("actions").add("grass_management.court_panel", GrassCourtPanel);
