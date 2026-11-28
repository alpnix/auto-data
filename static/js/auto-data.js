/* auto-data: browser-side helpers shared by every page.

   Keys     the visitor's API keys, kept only in this browser (localStorage) and sent with
            each API call in the X-Auto-Data-Keys header (base64 JSON). The server uses them
            for that request and never stores them. Edited in the "keys" dialog in the nav.
   Config   on the hosted site, the config generated on /setup is kept here as well and sent
            with research runs (the server's disk is read-only and shared by all visitors).
   stream   POST + Server-Sent Events reader (EventSource can't POST or send headers).

   window.AUTO_DATA = {hosted, maxEntities} is set by each template before this file loads. */
(function () {
    const KEYS_STORE = 'auto-data.keys';
    const CONFIG_STORE = 'auto-data.config';
    const REPO = 'https://github.com/alpnix/c2i-data-collection';
    const flags = window.AUTO_DATA || {};

    const KEY_GROUPS = [
        { title: 'Model (one is enough)', keys: [
            ['ANTHROPIC_API_KEY', 'Anthropic API key', 'sk-ant-…'],
            ['OPENAI_API_KEY', 'OpenAI API key', 'sk-…'],
            ['DEEPSEEK_API_KEY', 'DeepSeek API key', 'sk-…'],
            ['AWS_BEARER_TOKEN_BEDROCK', 'Amazon Bedrock API key', 'Bedrock API key'],
            ['AWS_REGION', 'Bedrock region', 'us-east-1'],
        ]},
        { title: 'Web search (needed for research runs)', keys: [
            ['SERPER_API_KEY', 'Serper API key', 'serper.dev key'],
            ['GOOGLE_CUSTOM_SEARCH_KEY', 'Google Custom Search key', 'optional fallback'],
            ['GOOGLE_CSE_ID', 'Google CSE id', 'optional fallback'],
        ]},
    ];

    function read(name) {
        try { return localStorage.getItem(name); } catch (e) { return null; }
    }
    function write(name, value) {
        try {
            if (value == null) localStorage.removeItem(name); else localStorage.setItem(name, value);
            return true;
        } catch (e) { return false; }
    }

    const keys = {
        get() {
            try { return JSON.parse(read(KEYS_STORE) || '{}') || {}; } catch (e) { return {}; }
        },
        set(obj) {
            const clean = {};
            Object.entries(obj).forEach(([k, v]) => { if (v && v.trim()) clean[k] = v.trim(); });
            write(KEYS_STORE, Object.keys(clean).length ? JSON.stringify(clean) : null);
            document.dispatchEvent(new CustomEvent('autodata:keys'));
        },
        count() { return Object.keys(keys.get()).length; },
    };

    const config = {
        get() { return read(CONFIG_STORE); },
        set(code) { return write(CONFIG_STORE, code); },
        clear() { write(CONFIG_STORE, null); },
    };

    function headers(extra) {
        const h = Object.assign({}, extra || {});
        const k = keys.get();
        if (Object.keys(k).length) {
            const json = JSON.stringify(k);
            h['X-Auto-Data-Keys'] = btoa(String.fromCharCode(...new TextEncoder().encode(json)));
        }
        return h;
    }

    function api(path, body) {
        return fetch(path, body === undefined ? { headers: headers() } : {
            method: 'POST',
            headers: headers({ 'Content-Type': 'application/json' }),
            body: JSON.stringify(body),
        });
    }

    /* POST `body` to `path` and call onEvent(type, data) for every SSE event.
       Resolves when the stream ends; rejects on HTTP or network errors. */
    async function stream(path, body, onEvent) {
        const res = await fetch(path, {
            method: 'POST',
            headers: headers({ 'Content-Type': 'application/json', 'Accept': 'text/event-stream' }),
            body: JSON.stringify(body),
        });
        if (!res.ok || !res.body) {
            throw new Error(res.status === 504 ? 'The run hit the server time limit (504)' : `Server error (${res.status})`);
        }
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        const dispatch = (raw) => {
            let type = 'message', data = '';
            raw.split('\n').forEach(line => {
                if (line.startsWith('event:')) type = line.slice(6).trim();
                else if (line.startsWith('data:')) data += line.slice(5).trim();
            });
            if (!data) return;
            let parsed;
            try { parsed = JSON.parse(data); } catch (e) { parsed = data; }
            onEvent(type, parsed);
        };
        for (;;) {
            const { value, done } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
            let cut;
            while ((cut = buffer.indexOf('\n\n')) !== -1) {  // events end with a blank line
                dispatch(buffer.slice(0, cut));
                buffer = buffer.slice(cut + 2);
            }
        }
        if (buffer.trim()) dispatch(buffer);
    }

    // Everything shown on the research page can come from scraped pages or LLM output, and this
    // origin holds the visitor's keys: escape every value put into innerHTML.
    function esc(value) {
        return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    }
    // Only plain http(s) URLs become links (never javascript:, data:, ...).
    function safeUrl(value) {
        const v = String(value ?? '').trim();
        return /^https?:\/\/[^\s"'<>]+$/i.test(v) ? v : null;
    }

    function download(filename, text, type) {
        const url = URL.createObjectURL(new Blob([text], { type: type || 'application/json' }));
        const a = Object.assign(document.createElement('a'), { href: url, download: filename });
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

    // ── keys dialog ──────────────────────────────────────────────────────────

    function buildDialog() {
        const dlg = document.createElement('dialog');
        dlg.className = 'keys-dialog';
        dlg.setAttribute('aria-labelledby', 'keys-title');
        const where = flags.hosted
            ? 'This hosted demo uses <b>only</b> the keys you enter here.'
            : 'Running locally: any field left blank falls back to your <code>.env</code>.';
        dlg.innerHTML = `
            <form method="dialog" class="keys-form">
                <div class="keys-head">
                    <h2 id="keys-title">Your API keys</h2>
                    <button type="button" class="keys-x" aria-label="Close" data-close>&times;</button>
                </div>
                <p class="keys-note">${where} Keys stay in this browser's storage and are sent only with
                    your own requests. The server uses them for that request and never saves them. Prefer
                    keys with low spending limits. You can also <a href="${REPO}#readme" target="_blank" rel="noopener">run it yourself</a>
                    with a <code>.env</code> file.</p>
                ${KEY_GROUPS.map(g => `
                    <fieldset>
                        <legend>${g.title}</legend>
                        ${g.keys.map(([name, label, ph]) => `
                            <label class="keys-row">
                                <span>${label}</span>
                                <input type="${name === 'AWS_REGION' || name === 'GOOGLE_CSE_ID' ? 'text' : 'password'}"
                                       name="${name}" placeholder="${ph}" autocomplete="off" spellcheck="false">
                            </label>`).join('')}
                    </fieldset>`).join('')}
                <div class="keys-actions">
                    <button type="submit" value="save">Save in this browser</button>
                    <button type="button" class="secondary" data-clear>Clear all</button>
                    <span class="keys-status" aria-live="polite"></span>
                </div>
            </form>`;
        document.body.appendChild(dlg);

        const form = dlg.querySelector('form');
        const fill = () => {
            const k = keys.get();
            form.querySelectorAll('input').forEach(i => { i.value = k[i.name] || ''; });
        };
        dlg.addEventListener('close', () => {
            if (dlg.returnValue !== 'save') return;
            const values = {};
            form.querySelectorAll('input').forEach(i => { values[i.name] = i.value; });
            keys.set(values);
        });
        dlg.querySelector('[data-close]').addEventListener('click', () => dlg.close('cancel'));
        dlg.querySelector('[data-clear]').addEventListener('click', () => {
            form.querySelectorAll('input').forEach(i => { i.value = ''; });
            keys.set({});
            dlg.querySelector('.keys-status').textContent = 'Cleared';
        });
        dlg.addEventListener('click', (e) => { if (e.target === dlg) dlg.close('cancel'); });
        return {
            open() {
                fill();
                dlg.returnValue = '';  // Esc keeps the previous returnValue; never let it mean "save"
                dlg.querySelector('.keys-status').textContent = '';
                dlg.showModal();
            },
        };
    }

    function mount() {
        const dialog = buildDialog();
        const links = document.querySelector('.nav-links');
        if (links) {
            const li = document.createElement('li');
            li.innerHTML = '<a href="#keys" class="keys-link">keys<span class="keys-count"></span></a>';
            links.appendChild(li);
            const label = li.querySelector('.keys-count');
            const refresh = () => {
                const n = keys.count();
                label.textContent = n ? ` · ${n}` : '';
                li.querySelector('a').classList.toggle('needs-keys', !!flags.hosted && !n);
            };
            refresh();
            document.addEventListener('autodata:keys', refresh);
            li.querySelector('a').addEventListener('click', (e) => { e.preventDefault(); dialog.open(); });
        }
        if (location.hash === '#keys') dialog.open();
        if (flags.hosted) {
            const bar = document.createElement('div');
            bar.className = 'hosted-bar';
            bar.innerHTML = `<div class="inner">Hosted demo: bring your own keys
                (<a href="#keys" data-open-keys>add keys</a>), runs are limited to ${flags.maxEntities} entities,
                and the vector store is local-only. For the full version,
                <a href="${REPO}#readme" target="_blank" rel="noopener">run it from GitHub</a>.</div>`;
            const nav = document.querySelector('.site-nav');
            if (nav) nav.after(bar);
            bar.querySelector('[data-open-keys]').addEventListener('click', (e) => { e.preventDefault(); dialog.open(); });
        }
        AutoData.openKeys = dialog.open;
    }

    const AutoData = { hosted: !!flags.hosted, maxEntities: flags.maxEntities || null,
                       keys, config, headers, api, stream, download, esc, safeUrl, openKeys: () => {} };
    window.AutoData = AutoData;
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
    else mount();
})();
