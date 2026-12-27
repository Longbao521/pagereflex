// Executed on the current document. The returned closure and its node references
// stay in this CDP object group. Only the redacted action description reaches Rust.
function bind(job, ax, ...nodes) {
    const doc = this;
    const norm = s => (s || '').trim().replace(/\s+/g, ' ');
    const visible = n => !!(n && n.isConnected && n.ownerDocument === doc &&
        n.getClientRects().length && getComputedStyle(n).visibility === 'visible' &&
        !n.closest('[inert],[aria-hidden=true],[aria-disabled=true]'));
    const enabled = n => visible(n) && !n.matches(':disabled,[aria-disabled=true]');
    const unique = (root, selector) => {
        const all = root?.querySelectorAll(selector);
        return all?.length === 1 ? all[0] : null;
    };
    const panel = unique(doc, '.panel');
    const group = unique(panel, '[role=group][aria-label="在售规格"]');
    const delivery = unique(panel, '[role=region][aria-label="配送信息"]');
    const heading = unique(doc, 'article h1,dialog[open] h2');
    const url = location.href;
    const subject = () => visible(heading) ? norm(heading.innerText) : null;
    const related = n => {
        const id = n?.getAttribute('aria-controls')?.trim();
        if (!id || /\s/.test(id)) return null;
        const target = unique(doc, '#' + CSS.escape(id));
        return target && panel?.contains(target) && target !== n ? target : null;
    };
    const intermediate = n => n && n.matches('button:enabled:not([aria-expanded])') &&
        !n.form && norm(n.textContent) === '选择容量' && group && related(n) === group;
    const opened = () => [...(panel?.querySelectorAll('button[aria-expanded=true]') || [])]
        .filter(enabled);
    const via = () => {
        const active = opened();
        const target = active.length === 1 ? related(active[0]) : null;
        return intermediate(target) && enabled(target) ? target : null;
    };
    const disclosures = () => [...(panel?.querySelectorAll('button[aria-expanded=false]') || [])]
        .filter(enabled);
    const sameName = (n, a) => {
        const label = norm(n.getAttribute('aria-label')), text = norm(n.innerText);
        return !n.hasAttribute('aria-labelledby') && (!label || label === a.name) &&
            (text ? text === a.name : label === a.name);
    };
    const describe = n => {
        const i = nodes.indexOf(n);
        const a = ax[i];
        const name = norm(n.innerText) || a?.name || '';
        const target = related(n);
        let effect = 'unknown';
        if (!a || a.role !== 'button' || !sameName(n, a) || n.form || !panel || !group) {
            effect = 'conflict';
        } else if (target && target === delivery) {
            effect = 'other';
        } else if (target && (target === group || intermediate(target))) {
            // A disclosure embedded in a different named region, or immediately
            // introducing a different region, conflicts with its declaration.
            // Proximity can only veto a claim, never authorize a click.
            const context = n.closest('[role=region]');
            const next = n.nextElementSibling;
            if ((context && panel.contains(context) && !context.contains(target)) ||
                (next?.matches('[role=region][aria-label]') && next !== target) ||
                /配送|运费|删除|付款|支付|下单|提交|购买|发送|确认订单/.test(name)) {
                effect = 'conflict';
            } else {
                effect = target === group ? 'options' : 'capacity';
            }
        }
        return {name, effect, handle:a?.ref || ''};
    };
    // A dialog may be rebound while keeping its old heading. The public item
    // identity and its detail URL must still agree at observation and at use.
    const sameProduct = () => {
        if (!panel?.dataset.product) return false;
        const id = encodeURIComponent(panel.dataset.product);
        return panel.closest('dialog[open]') ? location.hash === '#' + id :
            location.pathname === '/product/' + id;
    };
    const onProduct = () => visible(panel) && sameProduct() && subject() === job.model && location.href === url &&
        unique(doc, '.panel') === panel && unique(doc, 'article h1,dialog[open] h2') === heading &&
        (panel.closest('article,dialog[open]')?.contains(heading) ?? false);
    const formOk = f => f && f.method === 'get' && new URL(f.action).origin === job.origin &&
        new URL(f.action).pathname === '/' && !f.target;
    function operation(n, a) {
        if (!enabled(n) || !a || location.origin !== job.origin || location.href !== url) return null;
        if (a.role === 'searchbox' && n.matches('input[type=search][name=q]') &&
            n.form?.matches('[role=search]') && formOk(n.form) &&
            n.labels?.length === 1 && norm(n.labels[0].textContent) === a.name &&
            !n.hasAttribute('aria-labelledby') && !n.readOnly)
            return 'fill_model';
        if (a.role === 'link' && n.matches('a[href]') && n.origin === job.origin &&
            !n.target && !n.hasAttribute('download') && !n.hasAttribute('ping') &&
            !n.hasAttribute('aria-labelledby') && !n.username && !n.password &&
            (n.pathname.startsWith('/product/') || (n.pathname === '/' && n.hash &&
                new URL(n.href).searchParams.get('q') === a.name)) && n.closest('section[aria-label="商品列表"]') &&
            norm(n.getAttribute('aria-label')) === a.name &&
            norm(n.querySelector('strong,h2')?.innerText) === a.name) return 'open_model';
        if (a.role !== 'button' || !n.matches('button')) return null;
        if (n.form) {
            if (!formOk(n.form) || n.type !== 'submit' || !sameName(n, a) ||
                ['formaction','formmethod','formtarget'].some(attr => n.hasAttribute(attr)) ||
                n.form.elements.q?.value !== job.model) return null;
            if (n.form.matches('[role=search]') && a.name === '搜索') return 'search';
            if (n.form.matches('[aria-label="搜索结果分页"]') && a.name === '下一页' &&
                n.form.elements.page?.value === String(job.page+1)) return 'next_page';
            return null;
        }
        if (!onProduct() || !panel.contains(n) || !sameName(n, a) || visible(delivery)) return null;
        if (n.hasAttribute('aria-expanded')) {
            const targets = disclosures().map(describe);
            const positive = targets.filter(t => ['options', 'capacity'].includes(t.effect));
            if (!opened().length && !visible(group) && !targets.some(t => t.effect === 'conflict') &&
                positive.length === 1 && positive[0].handle === a.ref) return 'open_options';
            return null;
        }
        if (via() === n && !visible(group)) return 'choose_capacity';
        if (visible(group) && group.contains(n) && n.hasAttribute('aria-pressed') &&
            unique(panel, 'output[aria-label="当前报价"]')?.getAttribute('aria-busy') === 'false' &&
            a.name === job.spec) return 'select_spec';
        return null;
    }

    const controls = [];
    for (let i = 0; i < nodes.length; ++i) {
        const step = operation(nodes[i], ax[i]);
        if (step) controls.push({...ax[i], step});
    }
    const targets = disclosures().map(describe);
    const view = visible(panel) && subject() ? {
        model:sameProduct() ? subject() : "", url, targets, expanders:targets.map(t => t.name),
        capacity:!!via(), shipping:visible(delivery)
    } : null;

    if (view) {
        const choices = visible(group) ?
            [...group.querySelectorAll('button:enabled')].filter(enabled) : null;
        const out = unique(panel, 'output[aria-label="当前报价"]');
        const value = selector => norm(unique(out, selector)?.innerText);
        view.options = choices?.map(b => norm(b.innerText)) ?? null;
        view.selected = (choices || []).filter(b => b.getAttribute('aria-pressed') === 'true')
            .map(b => norm(b.innerText));
        view.quote = visible(out) && out.getAttribute('aria-busy') === 'false' ?
            {price:Number(value('.amount')), spec:value('.spec'), sku:value('.sku'),
                version:value('.version')} : null;
    }

    // A generation is a one-shot capability. Never re-resolve by index or text.
    // Retain both object identity and mutable semantics of the affected subtree.
    const region = onProduct() ? panel : doc.body;
    const markup = region.outerHTML;
    const unchanged = () => region.isConnected && doc === document && doc.defaultView === window &&
        region.outerHTML === markup && (!panel || unique(doc, '.panel') === panel);
    const members = () => [...region.querySelectorAll('button,input,a,form,[id],[role]')];
    const originals = members();
    let used = false;
    function consume(ref, step, text) {
        if (used) return false;
        used = true;
        const ix = ax.findIndex(a => a.ref === ref), n = nodes[ix];
        const current = members();
        if (!n || !unchanged() ||
            !controls.some(c => c.ref === ref && c.step === step) ||
            current.length !== originals.length ||
            current.some((c, i) => c !== originals[i]) ||
            operation(n, ax[ix]) !== step || (step === 'fill_model' ? text !== job.model : text !== null))
            return false;
        if (step === 'open_model' && ax[ix].name !== job.model) return false;
        if (step === 'fill_model') {
            n.focus();
            if (doc.activeElement !== n || operation(n, ax[ix]) !== step) return false;
            n.select();
            if (doc.activeElement !== n || !unchanged() || operation(n, ax[ix]) !== step) return false;
            // Write to this element directly. A later focus change cannot redirect the fill.
            Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(n, text);
            n.dispatchEvent(new Event('input', {bubbles:true}));
        } else {
            // A missing event or missing transition after dispatch is never a pre-click rejection.
            let received = false;
            const receipt = event => { received = event.composedPath()[0] === n; };
            n.addEventListener('click', receipt, {capture:true, once:true});
            HTMLElement.prototype.click.call(n);
            n.removeEventListener('click', receipt, true);
            if (!received) throw Error('missing event receipt');
            // Require the current request to begin, even when the default spec already matches.
            if (step === 'select_spec' &&
                unique(panel, 'output[aria-label="当前报价"]')?.getAttribute('aria-busy') !== 'true')
                return 'sent_unverified';
        }
        return true;
    }
    return {controls, view, consume};
}
