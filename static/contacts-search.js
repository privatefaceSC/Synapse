// The main search shares the existing message search and keeps the list mounted.
(() => {
    'use strict';
    const mobile = window.mobileChats;
    const { $, all, active, esc } = mobile;
    const column = $('#col-list');
    const close = $('#mob-search-close');
    if (!close) return;
    const input = $('#contact-search-input');
    const bar = input.closest('.contact-search');
    const list = $('#contact-list');
    const panel = $('#mob-search-panel');
    const chats = $('#mob-search-chats');
    const placeholder = input.placeholder;
    const viewport = window.visualViewport;

    function resize() {
        if (!active()) mobile.hideSearch();
        if (!$('#new-synapse-chat.active')) input.placeholder = active() ? 'Поиск' : placeholder;
    }
    resize();
    matchMedia('(max-width:767.98px)').addEventListener('change', resize);

    function fitPanel() {
        if (list.dataset.archiveMode === '1' || !column.classList.contains('mob-searching')) return;
        const top = Math.max(viewport?.offsetTop || 0, column.getBoundingClientRect().top);
        const bottom = viewport ? viewport.offsetTop + viewport.height : innerHeight;
        panel.style.height = Math.max(0, bottom - top - 62) + 'px';
        bar.style.setProperty('--search-pan', Math.max(0, top - column.getBoundingClientRect().top) + 'px');
    }
    viewport?.addEventListener('resize', fitPanel);
    viewport?.addEventListener('scroll', fitPanel);

    function render() {
        if (list.dataset.archiveMode === '1' || !column.classList.contains('mob-searching')) return;
        panel.scrollTop = 0;
        chats.replaceChildren();
        if ($('#new-synapse-chat.active')) return;
        const q = input.value.trim().toLowerCase();
        const hits = [];
        for (const wrap of all('.contact-row-wrap',list)) {
            if (wrap.dataset.archived === '1' || (!q && wrap.hidden)) continue;
            const name = $('.name',wrap)?.firstChild?.textContent.trim();
            const preview = $('.preview',wrap)?.textContent.trim() || '';
            if (!name || (q && !(name + ' ' + preview).toLowerCase().includes(q))) continue;
            const avatar = $('.avatar',wrap)?.cloneNode(true);
            if (avatar) avatar.setAttribute('aria-hidden','true');
            hits.push('<button type="button" data-chat="' + esc(wrap.dataset.contactId) + '">' +
                (avatar?.outerHTML || '') + '<span><strong>' + esc(name) + '</strong><small>' +
                esc(preview || wrap.dataset.messengers) + '</small></span></button>');
            if (hits.length >= (q ? 30 : 8)) break;
        }
        if (hits.length) chats.innerHTML = '<div>' + (q ? 'Чаты' : 'Недавние диалоги') + '</div>' + hits.join('');
        else if (!q) chats.innerHTML = '<div>Нет недавних диалогов</div>';
    }
    input.addEventListener('focus', () => {
        if (!active() || list.dataset.archiveMode === '1' || column.matches('.mob-editing,.mob-searching')) return;
        bar.style.setProperty('--search-rise', (bar.offsetTop - 8) + 'px');
        column.classList.add('mob-searching');
        fitPanel();
        render();
    });
    input.addEventListener('input', render);
    close.addEventListener('click', mobile.hideSearch);
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape') mobile.hideSearch();
    });
    chats.addEventListener('click', event => {
        const id = event.target.closest('button')?.dataset.chat;
        if (!id) return;
        const link = $('.contact-row-wrap[data-contact-id="' + CSS.escape(id) + '"] a.contact-row',list);
        if (link) link.click();
        else window.openContactSPA(id);
    });
})();
