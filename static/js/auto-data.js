/* auto-data: browser-side helpers shared by every page.

   Keys     the visitor's API keys, kept only in this browser (localStorage) and sent with
            each API call in the X-Auto-Data-Keys header (base64 JSON). The server uses them
            for that request and never stores them. Entered in the API keys card on /run and
            /setup (keysPanel): one dropdown per need (language model, web search) picks the provider.
   Config   on the hosted site, the job made on /setup is kept here as well and sent with
            runs of "Your job" (the server's disk is read-only and shared by all visitors).
   stream   POST + Server-Sent Events reader (EventSource can't POST or send headers).

   window.AUTO_DATA = {hosted, maxEntities} is set by each template before this file loads. */
(function () {
    const KEYS_STORE = 'auto-data.keys';
    const CONFIG_STORE = 'auto-data.config';
    const REPO = 'https://github.com/alpnix/auto-data';
    const flags = window.AUTO_DATA || {};

    // What a run needs, and the providers that can supply it. Each provider lists its fields as
    // [key name (must be in core/llm.py KEY_NAMES), label, placeholder, visible?].
    const NEEDS = [
        { id: 'llm', title: 'Language model', hint: 'Writes the config and extracts the data. One provider is enough.',
          providers: [
            { id: 'anthropic', label: 'Anthropic (Claude)', get: 'https://console.anthropic.com/settings/keys',
              fields: [['ANTHROPIC_API_KEY', 'Anthropic API key', 'sk-ant-…']] },
            { id: 'openai', label: 'OpenAI', get: 'https://platform.openai.com/api-keys',
              fields: [['OPENAI_API_KEY', 'OpenAI API key', 'sk-…']] },
            { id: 'deepseek', label: 'DeepSeek', get: 'https://platform.deepseek.com/api_keys',
              fields: [['DEEPSEEK_API_KEY', 'DeepSeek API key', 'sk-…']] },
            { id: 'bedrock', label: 'Amazon Bedrock', get: 'https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys.html',
              fields: [['AWS_BEARER_TOKEN_BEDROCK', 'Bedrock API key', 'Bedrock API key'],
                       ['AWS_REGION', 'Region', 'us-east-1', true]] },
          ] },
        { id: 'search', title: 'Web search', hint: 'Finds the pages the agent reads during research runs.',
          providers: [
            { id: 'serper', label: 'Serper (Google results)', get: 'https://serper.dev/api-key',
              fields: [['SERPER_API_KEY', 'Serper API key', 'serper.dev key']] },
            { id: 'google', label: 'Google Custom Search', get: 'https://developers.google.com/custom-search/v1/introduction',
              fields: [['GOOGLE_CUSTOM_SEARCH_KEY', 'Google API key', 'API key'],
                       ['GOOGLE_CSE_ID', 'Search engine ID', 'cx id', true]] },
          ] },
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

    // ── API keys card (rendered into #keys on /setup) ─────────────────────────

    /* Fill `root` with one row per need: a provider dropdown plus that provider's key fields.
       Typing saves to this browser (keys.set), which fires `autodata:keys` so model lists reload.
       Switching provider keeps the other provider's saved key, so several can be stored. */
    function keysPanel(root) {
        if (!root) return;
        const saved = () => keys.get();
        const hasKey = (p) => !!saved()[p.fields[0][0]];
        const note = flags.hosted
            ? 'This hosted demo uses <b>only</b> the keys you enter here.'
            : 'Running locally: leave these blank to use the keys in your <code>.env</code>.';
        root.innerHTML = `
            <p class="keys-note">${note} Keys stay in this browser and are sent only with your own
                requests; the server uses them for that request and never saves them. Prefer keys with
                low spending limits.</p>
            ${NEEDS.map(n => `
                <div class="key-need" data-need="${n.id}">
                    <div class="key-need-head"><span class="key-need-title">${n.title}</span><span class="key-need-hint">${n.hint}</span></div>
                    <div class="key-need-row">
                        <select aria-label="${n.title} provider">
                            ${n.providers.map(p => `<option value="${p.id}">${p.label}</option>`).join('')}
                        </select>
                        <div class="key-fields"></div>
                    </div>
                </div>`).join('')}
            <div class="keys-foot">
                <span class="keys-saved" aria-live="polite"></span>
                <button type="button" class="secondary" data-clear>Clear keys</button>
            </div>`;

        const savedLabel = root.querySelector('.keys-saved');
        const refreshSaved = () => {
            const names = NEEDS.flatMap(n => n.providers.filter(hasKey).map(p => p.label.replace(/ \(.*\)$/, '')));
            savedLabel.textContent = names.length ? `Saved in this browser: ${names.join(', ')}`
                : (flags.hosted ? 'No keys saved yet' : 'No keys saved: using .env');
            root.querySelectorAll('.key-need select').forEach(sel => {
                const need = NEEDS.find(n => n.id === sel.closest('.key-need').dataset.need);
                [...sel.options].forEach((o, i) => {
                    o.textContent = need.providers[i].label + (hasKey(need.providers[i]) ? '  ✓' : '');
                });
            });
        };

        let timer = null;
        const save = () => {
            const all = saved();
            root.querySelectorAll('.key-fields input').forEach(i => { all[i.name] = i.value; });
            keys.set(all);  // drops blanks, fires autodata:keys
            refreshSaved();
        };
        const renderFields = (needEl, provider) => {
            const box = needEl.querySelector('.key-fields');
            box.innerHTML = provider.fields.map(([name, label, ph, visible]) => `
                <input type="${visible ? 'text' : 'password'}" name="${name}" placeholder="${ph}"
                       aria-label="${label}" autocomplete="off" spellcheck="false"
                       class="${visible ? 'short' : ''}">`).join('')
                + `<a class="key-get" href="${provider.get}" target="_blank" rel="noopener">Get a key</a>`;
            const values = saved();
            box.querySelectorAll('input').forEach(i => {
                i.value = values[i.name] || '';
                i.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(save, 400); });
                i.addEventListener('change', () => { clearTimeout(timer); save(); });
            });
        };

        root.querySelectorAll('.key-need').forEach(needEl => {
            const need = NEEDS.find(n => n.id === needEl.dataset.need);
            const sel = needEl.querySelector('select');
            sel.value = (need.providers.find(hasKey) || need.providers[0]).id;
            renderFields(needEl, need.providers.find(p => p.id === sel.value));
            sel.addEventListener('change', () => {
                clearTimeout(timer);
                save();  // keep what was typed for the previous provider
                renderFields(needEl, need.providers.find(p => p.id === sel.value));
            });
        });
        root.querySelector('[data-clear]').addEventListener('click', () => {
            clearTimeout(timer);
            root.querySelectorAll('.key-fields input').forEach(i => { i.value = ''; });
            keys.set({});
            refreshSaved();
        });
        refreshSaved();
    }

    function mount() {
        // Pages can opt out (the overview explains the hosted limits in its own "Try it" section).
        if (!flags.hosted || document.body.dataset.hostedBar === 'off') return;
        const bar = document.createElement('div');
        bar.className = 'hosted-bar';
        bar.innerHTML = `<div class="inner">Hosted demo: bring your own API keys
            (<a href="/run#keys">add them on the Run page</a>), runs are limited to ${flags.maxEntities} entities,
            and the vector store is local-only. For the full version,
            <a href="${REPO}#readme" target="_blank" rel="noopener">run it from GitHub</a>.</div>`;
        const nav = document.querySelector('.site-nav');
        if (nav) nav.after(bar);
    }

    const AutoData = { hosted: !!flags.hosted, maxEntities: flags.maxEntities || null,
                       keys, config, headers, api, stream, download, esc, safeUrl, keysPanel };
    window.AutoData = AutoData;
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
    else mount();
})();
