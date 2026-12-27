// The SPA owns navigation and the composer. This module owns only the two
// mobile forum views and their scroll positions, keyed by contact.
(() => {
    'use strict';
    const { $, all, api, esc, icon, active } = window.mobileChats;
    const feed = $('#feed');
    const saved = new Map();
    const filters = {all:'Все', unread:'Непрочитанные', pinned:'Закрепы', sound:'Со звуком'};
    let listTop = null, refreshTimer = 0, touch = null;
    const compact = n => Number(n).toLocaleString('ru-RU', {notation:'compact', maximumFractionDigits:1});
    function state(id) {
        const key = String(id);
        if (!saved.has(key)) saved.set(key, {query:'', filter:'all', topics:[], top:0});
        return saved.get(key);
    }
    function leave(list, id) {
        clearTimeout(refreshTimer);
        touch = null;
        if (!id && active()) listTop = list.scrollTop;
        const picker = $('#forum-picker[data-mobile]');
        if (!picker) return;
        const s = state(id);
        s.top = $('.forum-rows', picker).scrollTop;
        s.rail = $('.forum-rail', picker).scrollTop;
        s.tabs = $('.forum-filters', picker).scrollLeft;
    }
    function restoreList(list) {
        if (listTop != null && active()) list.scrollTop = listTop;
        listTop = null;
    }
    function glyph(t) {
        if (t.icon) return '<span class="forum-emoji">' + esc(t.icon) + '</span>';
        const color = Number(t.icon_color) || 0x367ee7;
        return '<span class="forum-initial" style="background:#' +
            (color & 0xffffff).toString(16).padStart(6,'0') + '">' +
            esc(Array.from(t.title || '#')[0].toUpperCase()) + '</span>';
    }
    function badge(count, muted) {
        return Number(count) > 0 ? '<b class="forum-badge' + (muted ? ' muted' : '') +
            '" aria-label="Непрочитанных ' + Number(count) + '">' + compact(count) + '</b>' : '';
    }
    function subline(text) {
        const node = $('#feed-header .feed-header-context');
        if (node) node.textContent = text;
    }
    function draw(s, picker) {
        const q = s.query.trim().toLocaleLowerCase();
        const topics = s.topics.filter(t => (s.filter === 'all' ||
            (s.filter === 'sound' ? !t.muted : !!t[s.filter])) &&
            [t.title, t.last_author, t.last_preview].join(' ').toLocaleLowerCase().includes(q));
        const rows = $('.forum-rows', picker);
        const top = rows.scrollTop;
        rows.innerHTML = topics.map(t => {
            const date = t.last_at && new Date(t.last_at);
            const when = date && date.toDateString() !== new Date().toDateString()
                ? date.toLocaleDateString('ru-RU', {day:'2-digit', month:'2-digit'}) : t.last_time;
            return '<button class="fp-item' + (t.pinned ? ' pinned' : '') +
                '" data-topic-id="' + Number(t.id) + '" aria-current="' + (s.selected === Number(t.id)) + '">' +
                '<span class="forum-title">' + glyph(t) + '<strong>' + esc(t.title) + '</strong>' +
                (t.muted ? icon('bell-off') : '') + (t.pinned ? icon('pin') : '') +
                '<time>' + (t.closed ? icon('lock') : '') + esc(when || '') + '</time></span>' +
                '<span class="forum-author">' + esc(t.last_author || '') + '</span>' +
                '<span class="forum-preview">' + esc(t.last_preview || (t.closed ? 'Тема закрыта' : '')) +
                '</span>' + badge(t.unread, t.muted) + '</button>';
        }).join('') || '<p class="fp-status">' + (s.topics.length ? 'Ничего не найдено' : 'Пока нет тем') + '</p>';
        rows.scrollTop = top;
        all('[data-filter]', picker).forEach(b => b.setAttribute('aria-pressed', b.dataset.filter === s.filter));
        const n = s.topics.find(t => t.participants_count)?.participants_count;
        if (n) {
            const labels = {one:'участник', few:'участника', many:'участников'};
            subline(Number(n).toLocaleString('ru-RU') + ' ' + labels[new Intl.PluralRules('ru').select(n)]);
        } else subline('Темы сообщества');
    }
    function open(contact, pickMessenger) {
        const picker = $('#forum-picker'), s = state(contact.id);
        picker.dataset.mobile = '1';
        picker.innerHTML = '<div class="forum-tools"><label>' + icon('search') +
            '<input type="search" placeholder="Поиск" aria-label="Поиск по темам" autocomplete="off"></label>' +
            '<div class="forum-filters">' + Object.entries(filters).map(([k,v]) =>
                '<button data-filter="' + k + '">' + v + '</button>').join('') + '</div></div>' +
            '<div class="forum-split"><nav class="forum-rail" aria-label="Чаты"></nav>' +
            '<div class="forum-rows"><p class="fp-status" role="status">Загружаем темы…</p></div></div>';
        const rail = $('.forum-rail',picker), rows = $('.forum-rows',picker), input = $('input',picker);
        const current = String(contact.id);
        all('#contact-list .contact-row-wrap').forEach(w => {
            const id = w.dataset.contactId, avatar = $('.avatar', w);
            if (!avatar || !id || (id !== current && (w.hidden || w.style.display === 'none'))) return;
            const b = document.createElement('button');
            b.setAttribute('aria-label', $('.name', w)?.textContent.trim() || 'Чат');
            b.setAttribute('aria-current', id === current);
            b.append(avatar.cloneNode(true));
            b.insertAdjacentHTML('beforeend', badge(w.dataset.unreadCount, w.dataset.muted === '1'));
            if (id !== current) b.onclick = () => window.openContactSPA(id, pickMessenger(w), {replace:true});
            rail.append(b);
        });
        const selected = $('[aria-current=true]',rail);
        rail.scrollTop = s.rail ?? ((selected?.offsetTop || 0) - rail.clientHeight / 2);
        $('.forum-filters',picker).scrollLeft = s.tabs || 0;
        input.value = s.query;
        input.oninput = () => { s.query = input.value; draw(s,picker); rows.scrollTop = 0; };
        picker.onclick = e => {
            const filter = e.target.closest('[data-filter]');
            if (filter) { s.filter = filter.dataset.filter; draw(s,picker); rows.scrollTop = 0; }
        };
        if (s.topics.length) { draw(s,picker); rows.scrollTop = s.top; }
        async function refresh() {
            if (!picker.isConnected) return;
            try {
                if (!document.hidden) {
                    const data = await api('/contacts/' + contact.id + '/forum-topics.json');
                    if (!picker.isConnected) return;
                    if (JSON.stringify(data.topics) !== JSON.stringify(s.topics) || !s.topics.length) {
                        const first = !s.topics.length;
                        s.topics = data.topics || [];
                        draw(s,picker);
                        if (first) rows.scrollTop = s.top;
                    }
                }
            } catch {
                if (!s.topics.length) rows.innerHTML = '<p class="fp-status">Нет связи. Повторяем загрузку…</p>';
            }
            if (picker.isConnected) refreshTimer = setTimeout(refresh, 15000);
        }
        refresh();
    }
    function thread(c) {
        if (!active()) return;
        const s = state(c.id);
        s.selected = Number(c.topic_id);
        const t = s.topics.find(t => Number(t.id) === s.selected) || c.forum_topic || {};
        const title = $('#feed-header .fw-semibold');
        title.textContent = t.title || (s.selected === 1 ? 'Общая' : 'Тема #' + s.selected);
        if (t.muted ?? c.notifications_muted) title.insertAdjacentHTML('beforeend', icon('bell-off'));
        $('#feed-header .avatar').innerHTML = glyph(t);
        subline(c.display_name);
        const container = $('#messages-container');
        if (c.first_unread_id) container.dataset.boundary = c.first_unread_id;
        markBoundary(container);
    }
    function markBoundary(container) {
        if (!container.dataset.boundary) return;
        const row = $('.bubble-row[data-message-id="' + Number(container.dataset.boundary) + '"]',container);
        if (!row) {
            $('.forum-boundary', container)?.remove();
            return;
        }
        const marker = $('.forum-boundary', container) || document.createElement('div');
        marker.className = 'forum-boundary';
        marker.textContent = 'Непрочитанные сообщения';
        (row.closest('.media-album') || row).before(marker);
    }
    function scrollToBoundary() {
        $('.forum-boundary',feed)?.scrollIntoView({block:'start'});
    }
    // At the left edge Safari itself handles Back via popstate. Elsewhere,
    // only a clearly horizontal swipe in the same view activates the arrow.
    feed.addEventListener('touchstart', e => {
        const h = $('#feed-header[data-is-forum="1"]');
        const t = e.touches[0];
        touch = active() && h && e.touches.length === 1 && t.clientX > 22 &&
            !e.target.closest('input,textarea,.forum-filters,#composer,video,audio,.media-album')
            ? {x:t.clientX,y:t.clientY,h} : null;
    }, {passive:true});
    feed.addEventListener('touchcancel', () => { touch = null; });
    feed.addEventListener('touchend', e => {
        const start = touch;
        touch = null;
        if (!start?.h.isConnected || e.defaultPrevented) return;
        const t = e.changedTouches[0], dx = t.clientX - start.x;
        if (dx < 80 || dx < Math.abs(t.clientY - start.y) * 2.5) return;
        if (e.cancelable) e.preventDefault();
        $('[data-feed-back]', start.h)?.click();
    }, {passive:false});
    window.mobileForum = {open, thread, leave, restoreList, markBoundary, scrollToBoundary};
})();
