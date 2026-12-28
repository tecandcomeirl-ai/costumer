// Ejecutar con: node tests/js/alarm_test.mjs
import fs from 'fs';
import assert from 'assert';
let src = fs.readFileSync(new URL('../../static/src/js/court_panel.js', import.meta.url), 'utf8');
src = src.replace(/^import .*$/gm, '').replace('export class', 'class')
         .replace(/registry\.category[^\n]*\n?/, '')
         .replace('extends Component', '');
const Panel = new Function('useState', 'onWillStart', 'onWillUnmount', 'useService',
    src + '\nreturn GrassCourtPanel;')();

let clock = 0;                       // segundos simulados
globalThis.performance = { now: () => clock * 1000 };
const store = {};
globalThis.localStorage = { getItem: k => store[k] ?? null, setItem: (k, v) => { store[k] = v; } };

function make(court) {
    const p = Object.create(Panel.prototype);
    p.state = { tick: 0, data: { courts: [court] } };
    p.sound = { on: true, ringing: '' };
    p.fetchedAt = clock * 1000;
    p.rings = [];
    p.ring = (label) => p.rings.push([clock, label]);
    p.fired = new Set(JSON.parse(store.grass_fired_alarms || '[]'));
    return p;
}
const base = { id: 1, name: 'C1', session_id: 7, clock_running: true,
               elapsed_seconds: 0, remaining_seconds: 3600 };
const run = (p, secs) => { for (let i = 0; i < secs; i++) { clock++; p.checkAlarms(); } };

// 1) Fútbol de 1 h: 10,20,30,40,50 min y fin (60 min coincide con la marca 60 -> una sola vez)
clock = 0; let p = make({ ...base, game_mode: 'football' });
run(p, 3700);
assert.deepStrictEqual(p.rings.map(r => r[0]), [600, 1200, 1800, 2400, 3000, 3600], 'fútbol 1h');
console.log('OK fútbol 1h:', p.rings.map(r => r[0] / 60).join(', '), 'min');

// 2) Fútbol de 1h30: marcas cada 10 min y fin a los 90 min
clock = 0; for (const k in store) delete store[k];
p = make({ ...base, game_mode: 'football', remaining_seconds: 5400, session_id: 8 });
run(p, 5500);
assert.deepStrictEqual(p.rings.map(r => r[0] / 60), [10, 20, 30, 40, 50, 60, 70, 80, 90]);
console.log('OK fútbol 1h30:', p.rings.length, 'alarmas');

// 3) Vóley 1 h y 2 h: solo una alarma, al terminar
for (const hours of [1, 2]) {
    clock = 0; for (const k in store) delete store[k];
    p = make({ ...base, game_mode: 'volley', remaining_seconds: hours * 3600, session_id: 20 + hours });
    run(p, hours * 3600 + 120);
    assert.deepStrictEqual(p.rings.map(r => r[0]), [hours * 3600], 'vóley ' + hours);
    console.log(`OK vóley ${hours} h: 1 alarma a los`, p.rings[0][0] / 60, 'min');
}

// 4) Recarga de página: no repite alarmas ya sonadas (el conjunto persiste)
clock = 0; for (const k in store) delete store[k];
p = make({ ...base, game_mode: 'football', session_id: 30 });
run(p, 1230);                         // sonaron 10 y 20 min
assert.strictEqual(p.rings.length, 2);
const reloaded = make({ ...base, game_mode: 'football', session_id: 30,
                        elapsed_seconds: 1230, remaining_seconds: 2370 });
reloaded.fetchedAt = clock * 1000;
run(reloaded, 20);                    // sigue dentro de la ventana de 60 s de la marca de 20 min
assert.strictEqual(reloaded.rings.length, 0, 'no debe repetir tras recargar');
console.log('OK recarga: 0 alarmas repetidas');

// 5) Abrir el panel mucho después de una marca: no suena una alarma vieja
clock = 0; for (const k in store) delete store[k];
p = make({ ...base, game_mode: 'football', session_id: 31, elapsed_seconds: 1500, remaining_seconds: 2100 });
run(p, 30);
assert.strictEqual(p.rings.length, 0);
console.log('OK marca vieja ignorada');

// 6) En pausa (reloj detenido) no suena
clock = 0; for (const k in store) delete store[k];
p = make({ ...base, game_mode: 'football', session_id: 32, clock_running: false, elapsed_seconds: 590 });
run(p, 120);
assert.strictEqual(p.rings.length, 0);
console.log('OK pausa: no suena');

// 7) Prórroga: al agregar tiempo antes del fin, la alarma final se mueve
clock = 0; for (const k in store) delete store[k];
const court = { ...base, game_mode: 'volley', session_id: 33 };
p = make(court);
run(p, 3000);                         // faltan 10 min
court.elapsed_seconds = 3000; court.remaining_seconds = 600 + 1800; p.fetchedAt = clock * 1000;  // +30 min
run(p, 3000);
assert.deepStrictEqual(p.rings.map(r => r[0]), [5400], 'fin a los 90 min');
console.log('OK prórroga: alarma final a los', p.rings[0][0] / 60, 'min');

// 8) Próxima alarma mostrada en el panel
clock = 0; p = make({ ...base, game_mode: 'football', session_id: 34, elapsed_seconds: 250, remaining_seconds: 3350 });
assert.strictEqual(Math.round(p.nextAlarm(p.state.data.courts[0])), 350);
p = make({ ...base, game_mode: 'volley', session_id: 35, elapsed_seconds: 250, remaining_seconds: 3350 });
assert.strictEqual(Math.round(p.nextAlarm(p.state.data.courts[0])), 3350);
console.log('OK cuenta regresiva a la próxima alarma');
