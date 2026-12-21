#!/usr/bin/env node
/*
 * The one-line setup card, driven headless (run by test_bastion_setup_card.py,
 * which passes a payload made by the real bastion_enroll.pairing_code and
 * one_line, and what its code must decode to).
 *
 * Holds: the first line shown after the warning is the Windows one line, as
 * text; its code decodes to the redeem URL, the CA SHA-256 and the token the
 * server minted; the Copy buttons copy the two lines exactly; an address in the
 * pairing window is shown as text, never as markup; the countdown starts at the
 * window's length; "Open the window to this address" sets up again once,
 * with pair_from and the card's own token for the server to end, and a refusal
 * (a mistyped address) leaves the first card, its line, Copy buttons and
 * countdown in place with the reason beside the field; before setup, another
 * network's address is offered only where setup opens a pairing window, and is
 * one setup request with pair_from alone; and an answer with no one line shows
 * the card as before.
 *
 * Run: node scripts/test_network_one_line_card.js <payload.json>
 */
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

// NETWORK_APP_JS checks another copy (test_bastion_setup_card.py passes its own).
const APP = process.env.NETWORK_APP_JS || path.join(__dirname, '..', 'system-apps', 'network', 'app.js');

function makeEl() {
    const el = {
        _text: '', _on: {}, children: [], value: '',
        get textContent() { return this._text; },
        set textContent(v) { this._text = String(v == null ? '' : v); },
        _html: '',
        // Setting it to '' empties the element, as the DOM does (openInspector
        // clears its actions that way before adding the new buttons).
        get innerHTML() { return this._html; },
        set innerHTML(v) { this._html = String(v == null ? '' : v); if (this._html === '') this.children = []; },
        hidden: false, dataset: {}, style: {}, className: '',
        classList: { add() {}, remove() {}, toggle() {}, contains() { return false; } },
        addEventListener(ev, fn) { (this._on[ev] = this._on[ev] || []).push(fn); },
        click() { (this._on.click || []).forEach(fn => fn({ target: this })); },
        appendChild(c) { this.children.push(c); }, removeAttribute() {},
        setAttribute() {}, querySelectorAll() { return []; }, closest() { return null; },
        select() {}, focus() {},
    };
    return el;
}
let byId = {};
const doc = {
    getElementById: (id) => (byId[id] = byId[id] || makeEl()),
    createElement: () => makeEl(),
    querySelectorAll: () => [],
    querySelector: () => makeEl(),
    addEventListener() {},
    execCommand: () => true,
    body: makeEl(),
};
const copied = [];
const posts = [];
let answer = null;
// What POST /bastions/setup answers instead of `answer`, when set: a refusal.
let setupRefusal = null;
let listAnswer = { bastions: [] };
const reply = (ok, status, body, headers) => Promise.resolve({
    ok, status, json: () => Promise.resolve(body), text: () => Promise.resolve(JSON.stringify(body)),
    headers: { get: (k) => (headers && headers[k]) || null } });
// The owner passkey endpoints the card calls for a pairing check
// (routes/owner.py), in order, and what the device was asked.
const owner = [];
const device = { get: 0, create: 0 };
let regNeedsCode = false;
const sandbox = {
    document: doc,
    console,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    setInterval: () => 0, clearInterval() {}, setTimeout: () => 0, clearTimeout() {},
    fetch: (url, opts) => {
        const u = String(url);
        if (u.includes('/bastions/setup')) {
            posts.push(opts && opts.body);
            if (setupRefusal) {
                const r = setupRefusal;
                if (r.once) setupRefusal = null;
                return reply(false, r.status, { detail: r.detail },
                             r.stepUp ? { 'X-Cseries-Step-Up': r.stepUp } : null);
            }
            return reply(true, 200, answer);
        }
        if (u.startsWith('/api/owner/passkey/')) {
            const what = u.slice('/api/owner/passkey/'.length);
            const body = JSON.parse((opts && opts.body) || '{}');
            owner.push(what);
            if (what === 'register/options' && regNeedsCode && !body.code) {
                return reply(false, 403, { error: 'Adding a passkey needs the code from your authenticator too.',
                                           code_needed: true });
            }
            if (what.endsWith('/options')) return reply(true, 200, { options: { challenge: 'AAAA' }, ceremony: 'c1' });
            if (what === 'register/verify') {
                return reply(true, 200, { ok: true, recovery_codes: ['k7q2-x9m4-p3w8-z5n1-a6b2', '<b>x</b>'] });
            }
            return reply(true, 200, { ok: true, fresh_for_s: 300 });
        }
        if (u.endsWith('/api/network/bastions')) return reply(true, 200, listAnswer);
        return reply(true, 200, answer);
    },
    navigator: { userAgent: 'node', clipboard: { writeText: (t) => { copied.push(t); return Promise.resolve(); } },
                 credentials: {
                     get: () => { device.get++; return Promise.resolve({ toJSON: () => ({ id: 'cred', type: 'public-key' }) }); },
                     create: () => { device.create++; return Promise.resolve({ toJSON: () => ({ id: 'new', type: 'public-key' }) }); },
                 } },
    PublicKeyCredential: { parseRequestOptionsFromJSON: (o) => o, parseCreationOptionsFromJSON: (o) => o },
    atob, btoa,
    location: { href: 'http://localhost/', origin: 'http://localhost' },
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
function check(cond, msg) { checks++; console.log((cond ? '  PASS  ' : '  FAIL  ') + msg); if (!cond) failures.push(msg); }
const esc = (s) => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const unesc = (s) => String(s).replace(/&(amp|lt|gt|quot|#39);/g, (_, e) => ({ amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" }[e]));
let finished = false;
process.on('exit', (code) => {
    if (!finished && code === 0) {
        console.log('  FAIL  the gate ended without reaching the end — the card flow never settled');
        process.exitCode = 1;
    }
});

const given = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const settle = () => new Promise((resolve) => setTimeout(resolve, 30));
const actionsOf = () => doc.getElementById('inspector-actions').children;
const button = (label) => actionsOf().find(b => b.textContent === label);

async function run() {
    if (!App || typeof App.setupBastion !== 'function') {
        check(false, 'NetworkApp.setupBastion is exposed');
        return;
    }
    const one = given.payload.run.one_line;

    // 1. the one-line card
    answer = given.payload;
    await App.setupBastion();
    await settle();
    const card = doc.getElementById('inspector-body').innerHTML;
    const vals = [...card.matchAll(/<span class="net-field-val[^"]*">([\s\S]*?)<\/span><\/div>/g)].map(m => m[1]);
    // A command's words are wrapped in spans of their own (codeHTML); the text is the line.
    const textOf = (h) => unesc(String(h || '').replace(/<[^>]*>/g, ''));
    const markupOf = (h) => String(h || '').replace(/<\/?span[^>]*>/g, '');
    check(vals.length > 3 && vals[1].includes('id="pair-countdown"')
          && textOf(vals[2]) === one.windows && textOf(vals[3]) === one.unix
          && markupOf(vals[2]) === esc(one.windows) && markupOf(vals[3]) === esc(one.unix),
          'after the warning comes the pairing window, then the Windows one line, then the macOS / Linux one, as text');
    check([...card.matchAll(/<span class="net-field-val mono net-code">/g)].length >= 2
          && /<span class="net-code-long">&#39;skp_/.test(vals[2]) && /<span class="net-code-word">-Pair<\/span>/.test(vals[2]),
          'the two lines are shown as commands: a long word breaks at the box edge, -Pair is never split');
    const m = textOf(vals[2]).match(/'(skp_[A-Za-z0-9_-]+)'$/);
    let d = null;
    try { d = m && JSON.parse(Buffer.from(m[1].slice(4), 'base64url').toString('utf8')); } catch (e) { d = null; }
    check(d && JSON.stringify(Object.keys(d)) === '["v","u","ca","t"]' && d.v === 1
          && d.u === given.expect.u && d.ca === given.expect.ca && d.t === given.expect.t,
          'the shown line\'s code decodes to the redeem URL, the CA SHA-256 and the token the server minted');
    check(!card.includes(given.payload.pairing_window.address) && card.includes(esc(given.payload.pairing_window.address)),
          'the pairing window\'s address is shown as text, never as markup');
    check(doc.getElementById('pair-countdown').textContent === 'for 15:00 more',
          'the countdown starts at the window\'s 15 minutes');
    const win = button('Copy Windows line'), nix = button('Copy macOS / Linux line');
    check(!!win && !!nix && !button('Copy token'), 'the one-line card copies the two lines, not the token');
    if (win) win.click();
    if (nix) nix.click();
    check(copied.length === 2 && copied[0] === one.windows && copied[1] === one.unix,
          'Copy copies each line exactly');

    check(/The line above stops working, and this uses one more of the hour's pairing openings\./.test(unesc(card)),
          'the card says plainly that asking from it ends its line and uses one more of the hour\'s openings');

    // 2. asked from the card, refused (a mistyped address): the card stays,
    //    its line, Copy buttons and countdown with it; the reason is beside the field
    posts.length = 0;
    copied.length = 0;
    const countdownBefore = doc.getElementById('pair-countdown').textContent;
    const refusal = '192.168.1.5 is not a public address. Give the public address of the machine you are pairing.';
    setupRefusal = { status: 400, detail: refusal };
    doc.getElementById('pair-from-addr').value = '192.168.1.5';
    doc.getElementById('pair-from-go').click();
    await settle();
    setupRefusal = null;
    check(posts.length === 1 && JSON.parse(posts[0]).replaces === given.payload.token,
          'asked from the card, the request names the card\'s own token to end', posts);
    check(doc.getElementById('inspector-body').innerHTML === card && doc.getElementById('inspector').hidden === false,
          'a refused request leaves the first card on screen as it was');
    check(doc.getElementById('pair-countdown').textContent === countdownBefore,
          'a refused request leaves the countdown running where it was');
    // The same two buttons (a click relabels one "Copied ✓" until a timer this
    // sandbox never fires, so they are not found by label again).
    const still = actionsOf();
    if (win) win.click();
    if (nix) nix.click();
    check(still.length === 2 && still[0] === win && still[1] === nix
          && copied.length === 2 && copied[0] === one.windows && copied[1] === one.unix,
          'a refused request leaves the same Copy buttons, copying the first line');
    check(doc.getElementById('pair-from-error').textContent === refusal,
          'the refusal is shown beside the address field', doc.getElementById('pair-from-error').textContent);
    check(doc.getElementById('pair-from-go').disabled === false, 'the button works again after a refusal');

    // 3. asked from the card, answered: one request, pair_from and the card's token, a new card
    posts.length = 0;
    doc.getElementById('pair-from-addr').value = '  ' + given.elsewhere + ' ';
    doc.getElementById('pair-from-go').click();
    await settle();
    check(posts.length === 1 && posts[0] === JSON.stringify({ pair_from: given.elsewhere, replaces: given.payload.token }),
          'Open the window to this address sets up again once, with pair_from and the card\'s token', posts);
    posts.length = 0;
    doc.getElementById('pair-from-addr').value = '   ';
    doc.getElementById('pair-from-go').click();
    await settle();
    check(posts.length === 0, 'an empty address sets up nothing');

    // 4. before setup: offered only where setup opens a pairing window, and one request
    listAnswer = { bastions: [], pairing_window: true };
    await App.loadBastions({ keepInspector: true });
    check(doc.getElementById('gw-add-elsewhere').hidden === false,
          'beside Set up a bastion, another network is offered where setup opens a pairing window');
    listAnswer = { bastions: [], pairing_window: false };
    await App.loadBastions({ keepInspector: true });
    check(doc.getElementById('gw-add-elsewhere').hidden === true, '...and not where it does not');
    posts.length = 0;
    doc.getElementById('gw-add-elsewhere-addr').value = ' ' + given.elsewhere + '  ';
    App.setupFromElsewhere();
    await settle();
    check(posts.length === 1 && posts[0] === JSON.stringify({ pair_from: given.elsewhere }),
          'before setup, a machine on another network is one setup request with pair_from alone', posts);
    check(doc.getElementById('gw-add-elsewhere').open === false
          && doc.getElementById('gw-add-elsewhere-addr').value === ''
          && doc.getElementById('gw-add-elsewhere-form').hidden === true,
          'after that setup, the choice is closed, its address cleared and its form hidden');

    // 5. an answer with no one line: the card as before
    byId = {};
    const old = JSON.parse(JSON.stringify(given.payload));
    delete old.run.one_line;
    delete old.pairing_code;
    answer = old;
    await App.setupBastion();
    await settle();
    const oldCard = doc.getElementById('inspector-body').innerHTML;
    check(!!button('Copy token') && !!button('Copy pair command') && !button('Copy Windows line')
          && !oldCard.includes('Do it step by step') && oldCard.includes(esc(old.token)),
          'an answer with no one line shows the card as before');

    // 6. the Host wants a passkey check first (routes/network.py
    //    _pairing_check_needed): the card runs it right here, then sets up again once
    byId = {};
    answer = given.payload;
    posts.length = 0;
    owner.length = 0;
    const why = "Pairing a machine needs a check with this Host's passkey in the last five minutes.";
    setupRefusal = { status: 403, detail: why, stepUp: 'passkey', once: true };
    await App.setupBastion();
    await settle();
    check(!!button('Confirm with your passkey') && posts.length === 1
          && doc.getElementById('inspector-body').innerHTML.includes(esc(why)),
          'a refusal naming the passkey check turns the card into its reason and a Confirm with your passkey button');
    button('Confirm with your passkey').click();
    await settle();
    check(owner.join(',') === 'stepup/options,stepup/verify' && device.get === 1 && posts.length === 2,
          'Confirm runs the passkey check on this card (options, the device, verify), then sets up again once',
          owner);
    check(!!button('Copy Windows line'), '...and the one-line card follows, with no trip to another page');

    // 7. checked, and still refused: shown as it is, never looped
    byId = {};
    posts.length = 0;
    owner.length = 0;
    setupRefusal = { status: 403, detail: why, stepUp: 'passkey' };
    await App.setupBastion();
    await settle();
    button('Confirm with your passkey').click();
    await settle();
    setupRefusal = null;
    check(posts.length === 2 && !button('Confirm with your passkey')
          && doc.getElementById('inspector-body').innerHTML.includes(esc(why)),
          'a refusal after a passing check is shown as it is, and the card asks no second check', posts.length);

    // 8. a Host with no passkey of its own (a cloud owner who signs in with the
    //    machine's): the card adds one here, asks the code when the Host wants it,
    //    shows the recovery codes once, then confirms and sets up
    byId = {};
    posts.length = 0;
    owner.length = 0;
    device.get = 0;
    regNeedsCode = true;
    setupRefusal = { status: 403, stepUp: 'add-passkey', once: true,
                     detail: "Pairing a machine needs this Host's own passkey, and this Host has none yet." };
    await App.setupBastion();
    await settle();
    const add = button("Add this Host's passkey");
    check(!!add && doc.getElementById('inspector-body').innerHTML.includes('<div id="pk-code-box" hidden>'),
          "no Host passkey: the card offers Add this Host's passkey, the code box closed");
    add.click();
    await settle();
    check(doc.getElementById('pk-code-box').hidden === false && device.create === 0
          && /code from your authenticator/.test(doc.getElementById('pk-msg').textContent),
          'when the Host wants the authenticator code too, the box opens and says so', owner);
    doc.getElementById('pk-code').value = '123 456';
    add.click();
    await settle();
    const codesCard = doc.getElementById('inspector-body').innerHTML;
    check(device.create === 1 && owner.includes('register/verify') && posts.length === 1
          && codesCard.includes('k7q2-x9m4-p3w8-z5n1-a6b2') && codesCard.includes('&lt;b&gt;x&lt;/b&gt;')
          && !codesCard.includes('<b>x</b>'),
          'with the code the passkey is added, and its recovery codes are shown (as text) before anything else', owner);
    const kept = button('Kept them: confirm with your passkey');
    check(!!kept, 'the codes stay on screen until the person says they are kept');
    if (kept) kept.click();
    await settle();
    check(device.get === 1 && posts.length === 2 && !!button('Copy Windows line'),
          'then one passkey check and the setup again: the one-line card');
    regNeedsCode = false;

    // 9. "Open the window to this address" asks a check too (the first card's
    //    five minutes ran out): the first card stays, its line and countdown
    //    with it, the reason beside the field and a Confirm button there;
    //    checked and refused again, it is still the same card
    byId = {};
    answer = given.payload;
    await App.setupBastion();
    await settle();
    const first = doc.getElementById('inspector-body').innerHTML;
    check(first.includes('<button id="pair-from-check" class="cseries-btn" hidden>Confirm with your passkey</button>'),
          'the first card carries its own Confirm button, hidden until a check is asked');
    doc.getElementById('pair-from-check').hidden = true;   // as the markup above has it
    const tick = doc.getElementById('pair-countdown').textContent;
    const firstActions = actionsOf().slice();
    posts.length = 0;
    owner.length = 0;
    device.get = 0;
    setupRefusal = { status: 403, detail: why, stepUp: 'passkey', once: true };
    doc.getElementById('pair-from-addr').value = given.elsewhere;
    doc.getElementById('pair-from-go').click();
    await settle();
    const sameCard = () => doc.getElementById('inspector-body').innerHTML === first
        && doc.getElementById('pair-countdown').textContent === tick
        && actionsOf().length === firstActions.length && actionsOf().every((b, i) => b === firstActions[i]);
    check(posts.length === 1 && sameCard() && doc.getElementById('pair-from-check').hidden === false
          && doc.getElementById('pair-from-error').textContent === why && owner.length === 0,
          'another network, check asked: the first card stays with its line and countdown, the reason and Confirm beside the field');
    const gone = 'That pairing line was already used or replaced. Set up a bastion again.';
    setupRefusal = { status: 409, detail: gone };
    doc.getElementById('pair-from-check').click();
    await settle();
    setupRefusal = null;
    check(owner.join(',') === 'stepup/options,stepup/verify' && device.get === 1 && posts.length === 2
          && JSON.parse(posts[1]).replaces === given.payload.token,
          'Confirm beside the field runs the check, then asks the same window again once', owner);
    check(sameCard() && doc.getElementById('pair-from-error').textContent === gone
          && doc.getElementById('pair-from-check').hidden === true,
          'refused after the check: still the first card, line and countdown, the reason beside the field',
          doc.getElementById('pair-from-error').textContent);
}

run().catch((e) => check(false, 'setupBastion threw: ' + e.message)).then(() => {
    finished = true;
    if (failures.length) {
        console.log(`\n${failures.length} of ${checks} failed`);
        process.exit(1);
    }
    console.log(`one-line setup card: ${checks}/${checks} checks passed`);
});
