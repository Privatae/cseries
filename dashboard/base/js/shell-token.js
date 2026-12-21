/**
 * ShellToken — the desktop shell's own scoped app token.
 *
 * The shell chrome polls three permission-gated routes to render itself:
 * /api/entity/state (the presence line), /api/inbox/unread-count and
 * /api/calendar/list (the circles badge). All three sit behind
 * `requires_permission`, which 401s a caller with no app token in EVERY
 * mode — so before this existed the shell's polls failed by construction
 * and presence.js retried the failure in a loop, forever.
 *
 * This fetches ONE token (GET /api/applications/shell-token) carrying
 * exactly read:session + read:inbox + read:calendar, and holds it in module
 * scope. Deliberately NOT a cookie: circles, claude-code and codespace are
 * still framed same-origin, and a cookie on the shell origin would ride
 * along on every fetch those apps make, handing them scopes they never
 * declared. A variable + an explicit header goes only where we put it.
 *
 * NO GATED CALL LEAVES WITHOUT IT. The pollers call `ShellToken.fetch()`,
 * which waits for the mint and only then sends the request with the token on
 * it. Right after a page load the polls start at DOMContentLoaded, which comes
 * before the mint's answer; when callers took `headers()` straight away they
 * got `{}`, and every reload sent all three routes once with no token and
 * collected three 401s before the retry. Those 401s were not only noise: the
 * session keeper treats a same-origin 401 as "ask the router whether the
 * session still lives", so each reload also cost a renewal probe. When the
 * mint fails (offline, pod restarting, session gone), the call is not sent
 * at all and resolves to null; the next poll mints again. Nothing renders
 * through this, so waiting costs a poll its first few milliseconds, never a
 * paint.
 *
 * Re-mints on demand: the kernel secret rotates on container restart
 * (server/applications/tokens.py:14-19), which invalidates every token in
 * flight. `ShellToken.fetch()` answers a 401 by minting once more and sending
 * again, rather than 401ing until the tab is reloaded; `ShellToken.retry()`
 * does the re-mint alone.
 */
const ShellToken = (() => {
    let token = null;
    let inflight = null;

    async function fetchToken() {
        try {
            const r = await fetch('/api/applications/shell-token', {
                credentials: 'same-origin',
            });
            if (!r.ok) return null;
            const j = await r.json();
            return (j && typeof j.token === 'string' && j.token) ? j.token : null;
        } catch (_) {
            // Offline / pod restarting. Callers degrade; retry() picks it up.
            return null;
        }
    }

    function ensure() {
        if (token) return Promise.resolve(token);
        if (!inflight) {
            inflight = fetchToken().then((t) => {
                token = t;
                inflight = null;
                return t;
            });
        }
        return inflight;
    }

    // `stale` is the token a caller just saw refused. When two polls are
    // refused together, the second joins the mint the first started (or takes
    // the token it already brought) instead of minting again.
    function remint(stale) {
        if (stale !== undefined) {
            if (token && token !== stale) return Promise.resolve(token);
            if (!token && inflight) return inflight;
        }
        token = null;
        inflight = null;
        return ensure();
    }

    return {
        /** Kick off the mint. Safe to call more than once; only one is in flight. */
        init() { ensure(); },

        /**
         * Headers for a gated shell call. Returns {} when no token has landed
         * yet — never blocks, never throws.
         */
        headers() {
            return token ? { 'X-Application-Token': token } : {};
        },

        /** Resolves to the token once the mint has answered, or null if it failed. */
        ready() { return ensure(); },

        /**
         * fetch() for a gated shell route: waits for the token and sends the
         * request only with it. Resolves to null, sending nothing, when no
         * token could be minted. A 401 means the token went stale (the kernel
         * secret rotated): mint once more and send once more.
         */
        async fetch(url, init) {
            const send = (t) => fetch(url, Object.assign({ credentials: 'same-origin' }, init || {}, {
                headers: Object.assign({}, (init && init.headers) || {}, { 'X-Application-Token': t }),
            }));
            const first = await ensure();
            if (!first) return null;
            const r = await send(first);
            if (r.status !== 401) return r;
            const again = await remint(first);
            return again ? send(again) : r;
        },

        /**
         * Drop the current token and mint another. Call this when a gated
         * shell route answered 401, which means the kernel secret rotated
         * under us. Resolves to the new token, or null if the mint failed.
         */
        retry() { return remint(); },
    };
})();

window.ShellToken = ShellToken;
ShellToken.init();
