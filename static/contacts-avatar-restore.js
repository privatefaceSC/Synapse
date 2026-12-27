/* Recover missing visible Telegram avatars without queuing a whole chat list. */
(() => {
    'use strict';
    const list = document.querySelector('#contact-list');
    if (!list) return;
    const observed = new WeakSet(), pending = new Set(), cache = new Map(), retry = new Map();
    const queue = [];
    let running = false, scanFrame = 0;
    const eligible = row => row?.isConnected && !row.hidden &&
        (row.dataset.messengers || '').split(',').includes('Telegram') &&
        /^\d+$/.test(row.dataset.contactId || '') && !!row.querySelector('.avatar');
    function show(row, url) {
        if (!eligible(row)) return;
        const face = row.querySelector('.avatar');
        if (face.querySelector('img')) return;
        const img = document.createElement('img');
        img.alt = '';
        img.src = url;
        face.replaceChildren(img);
    }
    function enqueue(row) {
        if (!eligible(row) || row.querySelector('.avatar img')) return;
        const id = row.dataset.contactId;
        if (cache.has(id)) return show(row, cache.get(id));
        if (pending.has(id) || (retry.get(id) || 0) > Date.now()) return;
        pending.add(id);
        queue.push(id);
        pump();
    }
    async function pump() {
        if (running) return;
        running = true;
        try {
            while (queue.length) {
                const id = queue.shift();
                try {
                    const row = list.querySelector('.contact-row-wrap[data-contact-id="' + id + '"]');
                    if (!eligible(row) || row.querySelector('.avatar img')) continue;
                    const bounds = row.getBoundingClientRect(), viewport = list.getBoundingClientRect();
                    if (bounds.bottom < viewport.top - 100 || bounds.top > viewport.bottom + 100) continue;
                    const res = await fetch('/contacts/' + encodeURIComponent(id) + '/telegram-avatar',
                        {credentials:'same-origin'});
                    if (!res.ok) {
                        const delay = res.status === 404 ? 300000 : res.status === 429 ? 5000 : 30000;
                        retry.set(id, Date.now() + delay);
                        if (res.status === 429) setTimeout(() => enqueue(row), delay + 100);
                        continue;
                    }
                    const blob = await res.blob();
                    if (!blob.type.startsWith('image/') || !blob.size || blob.size > 1048576) continue;
                    const url = URL.createObjectURL(blob);
                    cache.set(id, url);
                    while (cache.size > 64) {
                        const oldest = cache.keys().next().value;
                        URL.revokeObjectURL(cache.get(oldest));
                        cache.delete(oldest);
                    }
                    list.querySelectorAll('.contact-row-wrap[data-contact-id="' + id + '"]')
                        .forEach(row => show(row, url));
                } catch (_) {
                    retry.set(id, Date.now() + 30000);
                } finally {
                    pending.delete(id);
                }
            }
        } finally { running = false; }
    }
    const observer = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
        for (const entry of entries) if (entry.isIntersecting) enqueue(entry.target);
    }, {root:list, rootMargin:'100px 0px'}) : null;
    function scan() {
        scanFrame = 0;
        list.querySelectorAll('.contact-row-wrap[data-contact-id]').forEach(row => {
            if (!eligible(row)) return;
            const url = cache.get(row.dataset.contactId);
            if (url) show(row, url);
            if (!observed.has(row)) {
                observed.add(row);
                if (observer) observer.observe(row); else enqueue(row);
            }
        });
    }
    function schedule() { if (!scanFrame) scanFrame = requestAnimationFrame(scan); }
    new MutationObserver(schedule).observe(list, {childList:true, subtree:true});
    // A cached avatar may have disappeared from disk since the row rendered.
    list.addEventListener('error', event => {
        const img = event.target;
        const row = img?.closest?.('.contact-row-wrap');
        if (img?.tagName !== 'IMG' || !eligible(row) || !img.closest('.avatar')) return;
        const face = img.parentElement;
        face.textContent = (row.querySelector('.name')?.textContent || '?').trim().slice(0, 1).toUpperCase() || '?';
        if (img.src.startsWith('blob:')) {
            URL.revokeObjectURL(img.src);
            cache.delete(row.dataset.contactId);
            retry.set(row.dataset.contactId, Date.now() + 300000);
            return;
        }
        enqueue(row);
    }, true);
    // Transient network errors can recover without needing a new incoming message.
    setInterval(() => {
        const viewport = list.getBoundingClientRect();
        list.querySelectorAll('.contact-row-wrap[data-contact-id]').forEach(row => {
            if (!eligible(row) || row.querySelector('.avatar img')) return;
            const bounds = row.getBoundingClientRect();
            if (bounds.bottom >= viewport.top && bounds.top <= viewport.bottom) enqueue(row);
        });
    }, 30000);
    window.addEventListener('pagehide', event => {
        if (event.persisted) return;
        for (const url of cache.values()) URL.revokeObjectURL(url);
        cache.clear();
    });
    scan();
})();
