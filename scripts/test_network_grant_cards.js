#!/usr/bin/env node
/*
 * Network app, NAC, Management: machine permissions that can be told apart and
 * do not pile up.
 *
 * Holds, against the REAL app.js in a minimal DOM sandbox:
 *   - each card leads with its short number and a plain label: the machine and
 *     what it allows (the server's words, escaped), then when it ends; a draft
 *     says when it lapses and which permission approving it replaces;
 *   - an expired permission and a draft that lapsed unanswered leave the main
 *     list for a collapsed "Ended" section; a lapsed draft can be removed and
 *     never approved; the lane counts only what still waits.
 *
 * Run: node scripts/test_network_grant_cards.js   (NETWORK_APP_JS=<file> to point at another app.js)
 */
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

const APP = process.env.NETWORK_APP_JS || path.join(__dirname, '..', 'system-apps', 'network', 'app.js');

function makeEl() {
    return {
        innerHTML: '', textContent: '', value: '', hidden: false, dataset: {}, style: {},
        classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
        listeners: {},
        addEventListener(t, f) { this.listeners[t] = f; }, appendChild() {}, removeAttribute() {},
        setAttribute() {}, getAttribute() { return null; }, querySelector() { return makeEl(); },
        querySelectorAll() { return []; }, closest() { return null; },
    };
}
const els = {};
let checked = [];
const doc = {
    getElementById: (id) => (els[id] = els[id] || makeEl()),
    createElement: () => makeEl(),
    querySelectorAll: (sel) => (/input\[name=purpose\]:checked/.test(sel) ? checked.map(v => ({ value: v })) : []),
    querySelector: () => makeEl(),
    addEventListener() {},
    body: makeEl(),
};
const calls = [];
let proposeAnswer = { status: 200, body: { id: 1, state: 'draft' } };
function respond(status, body) {
    return Promise.resolve({ ok: status < 400, status, json: async () => body, text: async () => JSON.stringify(body) });
}
const sandbox = {
    document: doc, console,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    setInterval: () => 0, clearInterval() {}, setTimeout: () => 0, clearTimeout() {},
    fetch: (url, opts) => {
        calls.push({ url, opts });
        if (url.endsWith('/nac/mgmt/purposes')) {
            return respond(200, { purposes: [
                { name: 'contain', job: 'stop an AI agent or unrecognised program the machine detected', asks: 'every stop', ops: ['contain'] },
                { name: 'observe', job: 'watch the <b>health</b>', asks: '', ops: ['uptime'] },
            ] });
        }
        if (url.endsWith('/nac/mgmt/grant/propose')) return respond(proposeAnswer.status, proposeAnswer.body);
        return Promise.reject(new Error('no network in this test'));
    },
    navigator: { userAgent: 'node' },
    location: { href: 'http://localhost/', origin: 'http://localhost' },
    Date,
};
sandbox.addEventListener = () => {};
sandbox.removeEventListener = () => {};
sandbox.MessageChannel = function () { this.port1 = {}; this.port2 = {}; };
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(
    fs.readFileSync(path.join(__dirname, '..', 'dashboard', 'base', 'js', 'sandbox-csp.js'), 'utf8'),
    sandbox, { filename: 'sandbox-csp.js' });
vm.runInContext(fs.readFileSync(APP, 'utf8'), sandbox, { filename: 'app.js' });

const App = sandbox.window.NetworkApp;
const failures = [];
let checks = 0;
function check(cond, msg) { checks++; if (!cond) failures.push(msg); }

const DAY = 86400e3;
const iso = (ms) => new Date(Date.now() + ms).toISOString();

(() => {
    check(!!App && typeof App.renderNacGrants === 'function' && typeof App.grantLabel === 'function',
          'renderNacGrants and grantLabel are exported');
    if (failures.length) return;
    App.state.nac.suspended = [];
    App.state.nac.grants = [
        { id: 3, number: 3, server: 'build-server', label: 'build-server: watch its health', status: 'approved',
          ops: ['uptime'], deny: [], expires_at: iso(12 * DAY + 3600e3), expired: false, revoke_needs_code: false },
        { id: 4, number: 4, server: 'build-server', label: 'build-server: watch its health (only observe:disk)',
          status: 'approved', ops: ['observe:disk'], deny: [], expires_at: iso(-2 * DAY), expired: true, revoke_needs_code: false },
        { id: 7, number: 7, server: 'build-server', label: 'build-server: watch its health, manage AI models',
          status: 'draft', ops: ['uptime', 'model:list'], deny: [], lapses_at: iso(20.5 * 3600e3), replaces: [3] },
        { id: 8, number: 8, server: 'home-laptop', label: 'home-laptop: <b>read documents</b>',
          status: 'lapsed', ops: ['ctx_extract'], deny: [] },
    ];
    App.renderNacGrants({});
    const html = els['nac-grants-list'].innerHTML;
    const cut = html.indexOf('nac-grants-ended');
    const main = cut === -1 ? html : html.slice(0, cut);
    const ended = cut === -1 ? '' : html.slice(cut);

    check(/<span class="nac-grant-num">#3<\/span>/.test(main) && /<span class="nac-grant-num">#7<\/span>/.test(main),
          'each card in force leads with its number');
    check(main.includes('build-server: watch its health · ends in 12d'),
          'an approved card leads with the machine, what it allows and when it ends: ' + main.slice(0, 400));
    check(main.includes('build-server: watch its health, manage AI models · waiting for you, lapses in 20h'),
          'a draft says it waits for the person and when it lapses');
    check(main.includes('approving it replaces #3'), 'a draft says which permission approving it replaces');
    check(!/data-grant-number="4"/.test(main) && !/data-grant-number="8"/.test(main),
          'an expired grant and a lapsed draft leave the main list');
    check(cut !== -1 && /<summary>Ended · 2<\/summary>/.test(ended)
          && /data-grant-number="4"/.test(ended) && /data-grant-number="8"/.test(ended),
          'they sit in a collapsed Ended section with its count');
    check(/<details class="nac-grants-ended">/.test(html) && !/<details class="nac-grants-ended" open/.test(html),
          'the Ended section starts closed');
    const lapsedCard = ended.slice(ended.indexOf('data-grant-number="8"'));
    check(lapsedCard.includes('data-nac-decline="grant:8"') && !lapsedCard.includes('data-nac-approve="grant:8"'),
          'a lapsed draft can be removed and never approved');
    check(lapsedCard.includes('lapsed unanswered'), 'a lapsed draft says it lapsed unanswered');
    check(!html.includes('<b>read documents</b>') && html.includes('&lt;b&gt;read documents&lt;/b&gt;'),
          "a label is the server's words and is escaped");
    check(els['nac-mgmt-count'].textContent === '1 pending',
          'the lane counts the one draft waiting, not the lapsed one: ' + els['nac-mgmt-count'].textContent);

    App.state.nac.grants = [App.state.nac.grants[1]];
    App.renderNacGrants({});
    const only = els['nac-grants-list'].innerHTML;
    check(only.includes('No permission in force') && /Ended · 1/.test(only),
          'with only ended permissions the main list says none is in force');
    check(App.grantLabel({ id: 9, server: '*', status: 'approved', expires_at: iso(3 * DAY + 60e3), expired: false })
          === 'every machine · ends in 3d', 'an older server without a label still gets the machine and the end');
})();
if (failures.length) {
    console.error(`FAIL ${failures.length}/${checks}`);
    failures.forEach(f => console.error('  - ' + f));
    process.exit(1);
}
console.log(`ok ${checks}/${checks} — each permission is numbered and labelled, and what ended is filed away`);
