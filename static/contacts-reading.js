// The scroll anchor can move backwards. The server read cursor only moves forwards.
window.chatReading = (() => {
    'use strict';
    const key = (id, m, topic) => ['synapse.read.1',
        document.querySelector('#contact-list')?.dataset.userId, id, m || '', topic || 0].join(':');
    function saved(id, m, topic) {
        try { return JSON.parse(localStorage.getItem(key(id, m, topic))); }
        catch { return null; }
    }

    function start(c, data, options) {
        const {id, messenger, topic_id} = data.contact;
        const storeKey = key(id, messenger, topic_id);
        const pending = new Set();
        const rows = new Map();
        let unseen = new Set(), localUnread = new Set(), count = 0, queued, timer, frame, anchor, measuredTop;
        let pinned = false, disposed = false, ready = false;
        let touching = false, lastScrollAt = -Infinity;
        const observer = new ResizeObserver(() => {
            if (!ready || disposed || !c.isConnected || !c.clientHeight) return;
            compensate();
            checkpoint();
            schedule();
        });
        const state = {update, leave, observeRows, restore, waitForScrollIdle,
                       count:() => count, more:false};

        function moved() { lastScrollAt = performance.now(); schedule(); }
        function touchStart() { touching = true; }
        function touchEnd(event) { touching = event.touches.length > 0; }
        async function waitForScrollIdle() {
            // Patching a page assigns scrollTop to preserve the reading line.
            // On iOS that assignment interrupts an active drag or momentum.
            while (!disposed && c.isConnected &&
                   (touching || performance.now() - lastScrollAt < 120)) {
                await new Promise(resolve => setTimeout(resolve, 40));
            }
            return !disposed && c.isConnected;
        }

        function observeRows() {
            observer.disconnect();
            observer.observe(c);
            rows.clear();
            for (const block of c.children) {
                if (block.matches('.media-album')) {
                    for (const row of block.querySelectorAll('.bubble-row')) rows.set(row.dataset.messageId,block);
                } else if (block.matches('.bubble-row')) rows.set(block.dataset.messageId,block);
                else continue;
                observer.observe(block);
            }
            // Patching can prepend a page, jump to a message or follow a send.
            // The caller chooses that position before the next layout frame.
            anchor = null;
            pinned = false;
            if (ready) schedule();
        }

        function checkpoint() {
            anchor = options.capture(c);
            measuredTop = c.scrollTop;
            pinned = !state.more && c.scrollHeight - c.clientHeight - measuredTop < 3;
        }
        function restore(target) {
            options.restore(c,target,rows.get(String(target.id)));
            checkpoint();
        }
        function compensate() {
            if (!anchor?.id) return;
            const movement = c.scrollTop - measuredTop;
            const gap = c.scrollHeight - c.clientHeight - c.scrollTop;
            // Keep following the end only if the reader hasn't scrolled away.
            if (pinned && !state.more && movement >= -.5) {
                if (gap > .5) c.scrollTop = c.scrollHeight;
                return;
            }
            const block = rows.get(String(anchor.id));
            if (!block?.isConnected) return;
            // Photo loads and momentum can move the anchor in the same frame.
            // Preserve the user's displacement, correcting layout shifts only.
            options.restore(c,anchor,block,movement);
        }

        function update(page) {
            state.more = page.has_newer;
            localUnread = new Set(page.messages.filter(m => m.unread).map(m => String(m.id)));
            unseen = new Set(page.messages.filter(m => m.unread || m.telegram_unread)
                .map(m => String(m.id)));
            for (const mid of pending) {
                if (!unseen.has(mid)) pending.delete(mid);
            }
            count = Math.max(0, page.contact.unread_count -
                [...pending].filter(mid => localUnread.has(mid)).length);
            if (page.contact.first_unread_id && !c.dataset.boundary) {
                c.dataset.boundary = page.contact.first_unread_id;
                window.mobileForum?.markBoundary(c);
            }
            if (ready) schedule();
        }

        function flush() {
            clearTimeout(timer);
            if (!queued) return;
            const mid = queued;
            queued = null;
            const sent = [...pending];
            fetch('/contacts/' + id + '/read', {
                method:'POST', credentials:'same-origin', keepalive:true,
                headers:{'X-Requested-With':'XMLHttpRequest'},
                body:new URLSearchParams({id:mid, m:messenger, topic_id:topic_id || ''})
            }).then(response => {
                if (!response.ok) throw Error();
                options.acknowledge(id);
            }).catch(() => {
                sent.forEach(i => pending.delete(i));
                if (!disposed) options.refresh();
            });
        }
        function remember() {
            if (!anchor?.id || !ready) return;
            try { localStorage.setItem(storeKey, JSON.stringify(anchor)); } catch {}
        }
        function measure(leaving = false) {
            frame = null;
            if (disposed || !ready || !c.isConnected || !c.clientHeight || document.hidden) return;
            // A scroll frame may run before ResizeObserver delivers its batch.
            compensate();
            checkpoint();
            const gap = c.scrollHeight - c.clientHeight - c.scrollTop;
            if (!leaving && state.more && gap < 320) options.next();
            const viewport = c.getBoundingClientRect();
            const read = [];
            for (const mid of unseen) {
                if (pending.has(mid)) continue;
                const row = rows.get(mid);
                if (!row?.isConnected) continue;
                const box = row.getBoundingClientRect();
                if (box.bottom > viewport.bottom + 1 && !pinned) break;
                read.push(mid);
            }
            if (read.length) {
                read.forEach(i => pending.add(i));
                count = pinned ? 0 : Math.max(0, count - read.filter(mid => localUnread.has(mid)).length);
                queued = read[read.length - 1];
                clearTimeout(timer);
                timer = setTimeout(flush, 230);
            }
            options.badge();
        }
        function schedule() {
            if (!frame && !disposed) frame = requestAnimationFrame(() => measure());
        }
        function hide() { remember(); flush(); }
        function visibility() {
            if (document.hidden) { touching = false; hide(); }
            else schedule();
        }
        function leave() {
            measure(true);
            hide();
            disposed = true;
            observer.disconnect();
            c.removeEventListener('scroll', moved);
            c.removeEventListener('touchstart', touchStart);
            c.removeEventListener('touchend', touchEnd);
            c.removeEventListener('touchcancel', touchEnd);
            window.removeEventListener('pagehide', hide);
            document.removeEventListener('visibilitychange', visibility);
        }
        update(data);
        observeRows();
        c.addEventListener('scroll', moved, {passive:true});
        c.addEventListener('touchstart', touchStart, {passive:true});
        c.addEventListener('touchend', touchEnd, {passive:true});
        c.addEventListener('touchcancel', touchEnd, {passive:true});
        window.addEventListener('pagehide', hide);
        document.addEventListener('visibilitychange', visibility);
        requestAnimationFrame(() => {
            if (disposed || !c.isConnected) return;
            const target = options.anchor;
            if (options.jump) options.jump();
            else if (target?.id && c.querySelector('.bubble-row[data-message-id="' + Number(target.id) + '"]')) {
                options.restore(c, target);
            } else if (c.querySelector('.forum-boundary')) {
                const marker = c.querySelector('.forum-boundary');
                const inset = parseFloat(getComputedStyle(c).scrollPaddingTop) || 0;
                c.scrollTop += marker.getBoundingClientRect().top - c.getBoundingClientRect().top - inset - 12;
            } else c.scrollTop = c.scrollHeight;
            ready = true;
            measure();
        });
        return state;
    }
    return {start, saved};
})();
