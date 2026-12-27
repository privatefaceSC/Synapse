(() => {
    'use strict';
    const mobile = window.mobileChats;
    const { $, active, api, reveal } = mobile;
    const column = $('#col-list');
    const title = $('#mob-title');
    const ribbon = $('#mob-stories');
    const track = $('.mob-story-track', ribbon);
    const desktop = $('#desk-stories');
    const wanted = () => active() || column.classList.contains('desk-stories-open');
    const archived = () => $('#contact-list').dataset.archiveMode === '1';
    const reads = new Map();
    let groups = [], expiresAt = 0, expiryTimer, refreshed = 0, loading = null;

    // Measure the fully spread row only when its geometry changes. While the
    // finger moves, the same buttons follow the shared CSS progress value.
    function layout() {
        if (!active() || !title || !track.clientWidth) return;
        const count = Math.min(groups.length, 3);
        const shift = (38 + (count - 1) * 19) / 2;
        const first = parseFloat(getComputedStyle(title).left) - title.offsetWidth / 2 - shift + 15.5;
        const offsets = Array.from(track.children, (button, i) =>
            first + Math.min(i, 2) * 19 - button.offsetLeft - button.offsetWidth / 2);
        title.style.setProperty('--story-shift', shift + 'px');
        offsets.forEach((value, i) => track.children[i].style.setProperty('--dx', value + 'px'));
        syncScroll();
    }
    function syncScroll() {
        track.style.setProperty('--scroll-x', track.scrollLeft + 'px');
    }
    track.addEventListener('scroll', syncScroll, {passive:true});
    new ResizeObserver(layout).observe(column);
    if (title) {
        title.onclick = () => reveal(Number(!column.classList.contains('mob-expanded')));
        const syncTitle = () => {
            const expanded = active() ? archived() || column.classList.contains('mob-expanded') : wanted();
            title.disabled = !active() || ribbon.hidden;
            title.setAttribute('aria-expanded', String(expanded));
            title.setAttribute('aria-label', title.disabled ? 'Чаты' :
                (expanded ? 'Чаты, свернуть истории' : 'Чаты, раскрыть истории'));
            for (let i = 3; i < track.children.length; ++i) track.children[i].inert = !expanded;
        };
        new MutationObserver(syncTitle).observe(column, {attributeFilter:['class']});
        new MutationObserver(syncTitle).observe(track, {childList:true});
        matchMedia('(max-width:767.98px)').addEventListener('change', syncTitle);
    }

    function paint(button, group) {
        const count = group.items.length;
        const step = 360 / count;
        const gap = count === 1 ? 0 : Math.min(1.3, step * .14);
        const seen = group.items.every(item => item.id <= group.read);
        button.classList.toggle('seen', seen);
        button.setAttribute('aria-label', group.name + (seen ? ', истории просмотрены' : ', новые истории'));
        const sectors = group.items.map((item, i) => {
            const color = item.id <= group.read ? 'var(--seen)' : 'hsl(' + (154 + 52 * i / count) + ' 76% 51%)';
            const start = step * i, end = start + step;
            return 'transparent ' + start + 'deg ' + (start + gap) + 'deg,' +
                color + ' ' + (start + gap) + 'deg ' + (end - gap) + 'deg,' +
                'transparent ' + (end - gap) + 'deg ' + end + 'deg';
        });
        $('.story-ring',button).style.background = 'conic-gradient(' + sectors.join(',') + ')';
    }
    function authorButton(group, index) {
        const button = document.createElement('button');
        button.type = 'button';
        button.dataset.peer = group.peer;
        button.innerHTML = '<span class="story-ring"><span class="story-face"></span></span><span class="story-label"></span>';
        const face = $('.story-face', button);
        face.textContent = Array.from(group.name)[0] || '•';
        face.style.background = 'hsl(' + Math.abs(group.peer % 360) + ' 56% 48%)';
        if (group.avatar) {
            const image = new Image();
            image.alt = '';
            image.draggable = false;
            if (index >= 5) image.loading = 'lazy';
            image.onerror = () => image.remove();
            image.src = group.avatar;
            face.append(image);
        }
        $('.story-label', button).textContent = group.name;
        paint(button, group);
        return button;
    }
    function render(incoming) {
        clearTimeout(expiryTimer);
        const now = Date.now();
        expiresAt = Infinity;
        groups = [];
        for (const group of incoming) {
            const items = group.items.filter(item => item.expires * 1000 > now);
            if (!items.length) continue;
            for (const item of items) expiresAt = Math.min(expiresAt, item.expires * 1000);
            groups.push({...group, items, read:Math.max(group.read || 0, reads.get(group.peer) || 0)});
        }
        ribbon.hidden = !groups.length;
        if (title) {
            title.disabled = !active() || ribbon.hidden;
            if (ribbon.hidden) title.style.removeProperty('--story-shift');
        }
        const x = track.scrollLeft;
        track.replaceChildren(...groups.map(authorButton));
        if (ribbon.hidden) return;
        track.scrollLeft = x;
        layout();
        expiryTimer = setTimeout(() => render(groups), Math.max(0, expiresAt - Date.now()));
    }
    document.addEventListener('synapse:story-read', ({detail:{peer,id}}) => {
        peer = Number(peer);
        reads.set(peer, Math.max(reads.get(peer) || 0, id));
        const index = groups.findIndex(g => g.peer === peer);
        if (index < 0) return;
        const group = groups[index];
        group.read = Math.max(group.read, id);
        paint(track.children[index], group);
    });
    track.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (!button || column.classList.contains('mob-pulling')) return;
        if (Date.now() >= expiresAt) render(groups);
        const index = groups.findIndex(g => g.peer === Number(button.dataset.peer));
        if (index >= 0) mobile.showStories(groups, index);
    });

    async function refresh() {
        if (!wanted() || document.hidden || loading) return;
        if (Date.now() >= expiresAt || Date.now() - refreshed > 55 * 60000) {
            render(Date.now() - refreshed > 55 * 60000 ? [] : groups);
        }
        if (Date.now() - refreshed < 60000) return;
        const request = loading = new AbortController();
        const timeout = setTimeout(() => request.abort(),15000);
        const pages = new Set();
        const authors = new Map();
        let state = '';
        try {
            do {
                pages.add(state);
                const params = new URLSearchParams();
                if (archived()) params.set('hidden', '1');
                if (state) params.set('state', state);
                const page = await api('/telegram/stories.json' + (params.toString() ? '?' + params : ''),null,request.signal);
                if (loading !== request) return;
                for (const group of page.groups) authors.set(group.peer, group);
                state = page.next;
            } while (state && !pages.has(state) && wanted() && !document.hidden);
            if (!wanted() || document.hidden) return;
            refreshed = Date.now();
            render(authors.values());
        } catch {
            // A disconnected account has no feed. Keep a recent successful
            // result through transient network failures, up to token expiry.
        } finally {
            clearTimeout(timeout);
            if (loading === request) loading = null;
        }
    }
    // On desktop, don't sync stories until the user actually opens the strip.
    let toggleId = 0;
    if (desktop) desktop.onclick = async () => {
        const id = ++toggleId;
        const open = column.classList.toggle('desk-stories-open');
        desktop.setAttribute('aria-expanded', String(open));
        if (!open) {
            loading?.abort();
            loading = null;
            desktop.removeAttribute('aria-busy');
            return;
        }
        desktop.setAttribute('aria-busy','true');
        await refresh();
        if (id !== toggleId) return;
        desktop.removeAttribute('aria-busy');
        if (active() || !wanted() || !ribbon.hidden) return;
        desktop.setAttribute('aria-expanded','false');
        column.classList.remove('desk-stories-open');
        mobile.toast(Date.now() - refreshed < 60000 ? 'Свежих историй нет' : 'Не удалось загрузить истории');
    };
    column.addEventListener('synapse:archive-change', () => {
        loading?.abort();
        loading = null;
        refreshed = 0;
        render([]);
        refresh();
    });
    document.addEventListener('visibilitychange', refresh);
    window.addEventListener('pageshow', refresh);
    matchMedia('(max-width:767.98px)').addEventListener('change', refresh);
    setInterval(refresh, 4 * 60000);
    refresh();
})();
