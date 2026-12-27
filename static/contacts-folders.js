// The rail scrolls independently. Only a horizontal swipe on the list changes folders.
(() => {
    'use strict';
    const mobile = window.mobileChats;
    const { $, all } = mobile;
    const list = $('#contact-list'), rail = $('#chat-folder-bar'), column = $('#col-list');
    if (!list) return;
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const services = $('#messenger-folders');
    let lastService;
    function positionPill(resizing) {
        const selected = $('.mf-btn.active', services);
        if (mobile.active() || !selected?.offsetWidth) {
            lastService = undefined;
            services.classList.remove('sliding');
            return;
        }
        const service = selected.dataset.folder;
        if (resizing || service !== lastService) {
            services.classList.toggle('sliding', !resizing && lastService !== undefined);
        }
        lastService = service;
        services.style.setProperty('--pill-x', selected.offsetLeft + 'px');
        services.style.setProperty('--pill-width', selected.offsetWidth + 'px');
    }
    // Both polling and drag-and-drop rebuild the service buttons. The rail
    // itself stays mounted, including when the user resizes the left pane.
    new MutationObserver(() => positionPill(false)).observe(services, {childList:true});
    new ResizeObserver(() => positionPill(true)).observe(services);
    // Wheel users need access to the offscreen tabs as well as trackpad users.
    for (const strip of [rail, services, $('.mob-story-track')]) {
        strip?.addEventListener('wheel', event => {
            if (mobile.active() || event.ctrlKey || event.shiftKey || event.deltaX ||
                !event.deltaY || strip.scrollWidth <= strip.clientWidth) return;
            event.preventDefault();
            strip.scrollLeft += event.deltaY * (event.deltaMode === 1 ? 18 : 1);
        }, {passive:false});
    }
    const timing = {duration:245, easing:'cubic-bezier(.2,.7,.25,1)'};
    let outgoing, incoming;

    // Keep only the visible rows while the live list is filtered. Polling, scroll
    // listeners and links always stay attached to the original list.
    function visiblePage() {
        const page = document.createElement('div');
        page.className = 'contact-list mob-folder-copy';
        page.inert = true;
        page.setAttribute('aria-hidden', 'true');
        const viewport = list.getBoundingClientRect();
        for (const row of list.children) {
            if (row.hidden) continue;
            const rect = row.getBoundingClientRect();
            if (rect.top >= viewport.bottom) break;
            if (rect.bottom <= viewport.top || !rect.height) continue;
            const copy = row.cloneNode(true);
            copy.removeAttribute('data-contact-id');
            if (!page.childElementCount) copy.style.marginTop = (rect.top - viewport.top) + 'px';
            page.append(copy);
        }
        all('[id]', page).forEach(node => node.removeAttribute('id'));
        return page;
    }

    mobile.switchFolder = (button, choose) => {
        if (!mobile.active()) {
            const refocus = button.parentElement === services && document.activeElement === button;
            choose();
            if (refocus) $('.mf-btn.active', services)?.focus({preventScroll:true});
            return;
        }
        const bar = button.parentElement, old = $('.active', bar);
        if (old === button) return;
        incoming?.cancel();
        outgoing?.remove();
        const animate = old && !reduced.matches && list.clientWidth && list.animate &&
            !column.matches('.mob-editing,.mob-searching');
        const page = animate ? visiblePage() : null;
        const left = old?.offsetLeft, width = old?.offsetWidth;
        const restoreFocus = document.activeElement === button;
        choose();
        list.scrollTop = 0;
        const selected = $('.active', bar);
        if (!selected) return;
        if (restoreFocus) selected.focus({preventScroll:true});
        bar.scrollTo({
            left:selected.offsetLeft - (bar.clientWidth - selected.offsetWidth) / 2,
            behavior:animate ? 'smooth' : 'auto'
        });
        if (!page || !selected.offsetWidth) return;
        const delta = left - selected.offsetLeft;
        const direction = delta < 0 ? 1 : -1;
        selected.style.setProperty('--folder-from', 'translateX(' + delta + 'px) scaleX(' +
            width / selected.offsetWidth + ')');
        selected.style.setProperty('--folder-motion', 'mob-folder-slide ' + timing.duration + 'ms ' + timing.easing);
        page.style.top = list.offsetTop + 'px';
        page.style.height = list.clientHeight + 'px';
        list.after(page);
        outgoing = page;
        const at = pos => ({transform:'translate3d(' + pos * 100 + '%,0,0)'});
        incoming = list.animate([at(direction), at(0)], timing);
        page.animate([at(0), at(-direction)], timing).onfinish = () => {
            page.remove();
            if (outgoing === page) outgoing = incoming = null;
        };
    };

    for (const bar of [rail, services]) {
        let start, moved;
        bar.addEventListener('pointerdown', e => {
            start = e.clientX;
            moved = false;
        });
        bar.addEventListener('pointermove', e => {
            if (e.buttons && Math.abs(e.clientX - start) > 7) moved = true;
        });
        bar.addEventListener('pointercancel', () => { moved = true; });
        bar.addEventListener('click', e => {
            if (!mobile.active() || !moved || !e.detail) return;
            e.preventDefault();
            e.stopImmediatePropagation();
        },true);
    }

    let swipe;
    list.addEventListener('touchstart', e => {
        swipe = null;
        if (!mobile.active() || list.dataset.archiveMode === '1' || rail.hidden || e.touches.length !== 1 ||
            column.matches('.mob-searching,.mob-editing,.mob-pulling') ||
            e.target.closest('button,input,[role=button],.creator-suggestions')) return;
        const {clientX:x, clientY:y} = e.touches[0];
        if (x > 18 && x < innerWidth - 18) swipe = {x,y,top:list.scrollTop};
    }, {passive:true});
    list.addEventListener('touchmove', e => {
        if (!swipe) return;
        const dx = Math.abs(e.touches[0].clientX - swipe.x);
        const dy = Math.abs(e.touches[0].clientY - swipe.y);
        if (e.touches.length !== 1 || (dy > 6 && dy >= dx) || list.scrollTop !== swipe.top)
            swipe = null;
    }, {passive:true});
    list.addEventListener('touchcancel', () => { swipe = null; });
    list.addEventListener('touchend', e => {
        const start = swipe;
        swipe = null;
        if (!start || e.defaultPrevented || column.matches('.mob-searching,.mob-editing,.mob-pulling')) return;
        const dx = e.changedTouches[0].clientX - start.x;
        const dy = e.changedTouches[0].clientY - start.y;
        if (Math.abs(dx) < Math.max(48, 1.6 * Math.abs(dy))) return;
        if (e.cancelable) e.preventDefault();
        const buttons = all('[data-chat-folder]', rail);
        const index = buttons.findIndex(btn => btn.classList.contains('active'));
        if (index >= 0) buttons[index - Math.sign(dx)]?.click();
    }, {passive:false});
})();
