(() => {
    'use strict';
    const mobile = window.mobileChats;
    const { $, all, api, active, esc } = mobile;
    const column = $('#col-list');
    const list = $('#contact-list');
    const row = $('#mob-archive');
    const inArchive = () => list.dataset.archiveMode === '1';
    const head = $('.archive-head',column);
    let preview;
    mobile.setArchive = (next, navigate = true) => {
        if (inArchive() === next) return;
        mobile.hideSearch();
        mobile.selection?.exit();
        if (column.dataset.section !== 'chats') $('#mob-tabs [data-section=chats]').click();
        mobile.resetHeader();
        head.hidden = !next;
        row.hidden = $('#mob-head').hidden = $('#mob-tabs').hidden = next;
        window.switchContactsArchive(next, next ? preview : null);
        preview = null;
        column.dispatchEvent(new Event('synapse:archive-change'));
        if (navigate) {
            history[next ? 'pushState' : 'replaceState']({contactId:null}, '',
                '/contacts' + (next ? '?archived=1' : ''));
        }
    };
    for (const link of [row,$('.archive-back',head),$('#mob-settings a[href="/contacts?archived=1"]')]) {
        link?.addEventListener('click', event => {
            if (!active() || event.defaultPrevented || event.button || event.metaKey ||
                event.ctrlKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            mobile.setArchive(link !== $('.archive-back',head));
        });
    }
    if (row) {
        // Fetch only when the row is revealed. Normal list updates also
        // cover archive actions from the context menu and multiple selection.
        const names = $('.archive-names', row);
        const count = $('.archive-count', row);
        let expanded = false, loading = null, dirty = false;
        async function refresh() {
            if (!expanded || inArchive() || !active() || document.hidden) return;
            if (loading) { dirty = true; return; }
            const request = loading = new AbortController();
            const timeout = setTimeout(() => request.abort(),12000);
            try {
                const { contacts } = await api('/contacts.json?archived=1',null,request.signal);
                if (loading !== request) return;
                preview = contacts;
                names.textContent = contacts.slice(0, 8).map(c => c.display_name).join(', ') || 'В архиве пока пусто';
                count.textContent = contacts.length;
                count.hidden = false;
            } catch {
                if (loading !== request) return;
                names.textContent = 'Открыть архив';
                count.hidden = true;
            } finally {
                clearTimeout(timeout);
                if (loading === request) {
                    loading = null;
                    if (dirty) { dirty = false; refresh(); }
                }
            }
        }
        function sync() {
            const visible = column.matches('.mob-archive-open:not(.mob-editing,.mob-searching,.d-none)');
            if (visible === expanded) return;
            expanded = visible;
            if (!expanded) {
                loading?.abort();
                loading = null;
                dirty = false;
                return;
            }
            refresh();
        }
        new MutationObserver(sync).observe(column, {attributeFilter:['class']});
        new MutationObserver(refresh).observe(list, {childList:true});
        window.addEventListener('pageshow', refresh);
        document.addEventListener('visibilitychange', refresh);
        sync();
    }

    const input = $('#contact-search-input');
    const close = $('#archive-search-close');
    if (!close) return;
    const originalPlaceholder = input.placeholder;
    const viewport = matchMedia('(max-width:767.98px)');
    function resize() {
        if (!active()) mobile.hideSearch();
        input.placeholder = active() ? 'Поиск' : originalPlaceholder;
    }
    // Safari keeps the layout viewport tall while the keyboard is visible.
    function fitResults() {
        if (inArchive() && window.visualViewport && column.classList.contains('mob-searching')) {
            column.style.setProperty('--archive-height', window.visualViewport.height + 'px');
        }
    }
    resize();
    viewport.addEventListener('change', resize);
    window.visualViewport?.addEventListener('resize', fitResults);
    input.addEventListener('focus', () => {
        if (!active() || !inArchive()) return;
        column.classList.add('mob-searching');
        fitResults();
    });
    close.addEventListener('click', mobile.hideSearch);
    input.addEventListener('keydown', event => {
        if (active() && event.key === 'Escape') mobile.hideSearch();
    });

    // Include name-only hits alongside message snippets, even if a chat
    // has no messages. Use the same result click handler and SPA history.
    mobile.archiveNameResults = q => {
        if (!active() || !inArchive()) return '';
        const hits = [];
        for (const chat of all('.contact-row-wrap[data-archived="1"]', list)) {
            const name = $('.name', chat)?.firstChild?.textContent.trim();
            if (!name || !name.toLowerCase().includes(q)) continue;
            hits.push('<button type="button" class="search-result" data-contact-id="' +
                esc(chat.dataset.contactId) + '"><span class="sr-name">' + esc(name) + '</span></button>');
        }
        return hits.length ? '<div class="archive-divider">Чаты</div>' + hits.join('') : '';
    };
})();
