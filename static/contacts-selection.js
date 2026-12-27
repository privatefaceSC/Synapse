// Mobile list editing. Keep IDs across contact polling and search changes.
(() => {
    'use strict';
    const mobile = window.mobileChats;
    const { $, all, api, toast } = mobile;
    const edit = $('#mob-edit');
    if (!edit) return;
    const column = $('#col-list'), list = $('#contact-list');
    const selected = new Set();
    const rows = () => all('.contact-row-wrap', list);
    const visible = row => !row.hidden && row.style.display !== 'none';
    const id = row => row.dataset.contactId;
    const editing = () => column.classList.contains('mob-editing');
    let saving = false, drag = null;
    const busy = () => saving || !!drag;

    const bar = document.createElement('nav');
    bar.className = 'mobile-only mob-glass';
    bar.id = 'mob-list-actions';
    bar.ariaLabel = 'Действия с чатами';
    bar.innerHTML = '<button data-action="read">Прочитать все</button>' +
        '<button data-action="archive">В архив</button><button data-action="delete">Удалить</button>';
    $('#mob-tabs').after(bar);
    const counter = document.createElement('strong');
    counter.id = 'mob-list-count';
    counter.setAttribute('aria-live', 'polite');
    edit.after(counter);

    function targets() {
        return rows().filter(row => selected.size ? selected.has(id(row)) : visible(row));
    }
    function unread(row) { return Number(row.dataset.unreadCount) > 0; }
    function update() {
        edit.disabled = busy();
        counter.textContent = selected.size ? 'Выбрано ' + selected.size : 'Чаты';
        const read = $('[data-action=read]', bar);
        read.textContent = selected.size ? 'Прочитать' : 'Прочитать все';
        read.disabled = busy() || !targets().some(unread);
        $('[data-action=archive]', bar).disabled =
            $('[data-action=delete]', bar).disabled = busy() || !selected.size;
    }
    function syncRows() {
        if (!editing()) return;
        const current = rows();
        const ids = new Set(current.map(id));
        for (const key of selected) if (!ids.has(key)) selected.delete(key);
        for (const row of current) {
            const link = $('.contact-row', row);
            link.setAttribute('role','checkbox');
            link.setAttribute('aria-checked', String(selected.has(id(row))));
            if (row.dataset.pinned !== '1' || $('.mob-pin-grip',row)) continue;
            const handle = document.createElement('button');
            handle.className = 'mob-pin-grip';
            handle.type = 'button';
            handle.ariaLabel = 'Изменить порядок закреплённых чатов';
            handle.setAttribute('aria-keyshortcuts', 'ArrowUp ArrowDown');
            row.append(handle);
        }
        update();
    }
    const refresh = new MutationObserver(changes => {
        if (changes.some(change => change.target === list)) syncRows();
        else if (!drag && changes.some(change => change.target.matches('.contact-row-wrap'))) update();
    });
    function toggle(row) {
        if (!editing() || busy()) return;
        if (!selected.delete(id(row))) selected.add(id(row));
        $('.contact-row',row).setAttribute('aria-checked', String(selected.has(id(row))));
        update();
    }
    function exit() {
        if (!editing()) return;
        refresh.disconnect();
        if (drag) finishDrag(false);
        selected.clear();
        column.classList.remove('mob-editing');
        const search = $('#contact-search-input');
        if (search.value && !column.classList.contains('mob-searching')) {
            search.value = '';
            search.dispatchEvent(new Event('input'));
        }
        edit.textContent = 'Изм.';
        edit.setAttribute('aria-pressed','false');
        for (const link of all('.contact-row[role=checkbox]',list)) {
            link.removeAttribute('role');
            link.removeAttribute('aria-checked');
        }
        for (const handle of all('.mob-pin-grip', list)) handle.remove();
    }
    mobile.selection = {toggle, exit, busy};
    edit.onclick = () => {
        if (editing()) return exit();
        if ($('#new-synapse-chat.active')) $('#new-synapse-chat').click();
        mobile.reveal(0);
        column.classList.remove('mob-fold-search');
        column.classList.add('mob-editing');
        edit.textContent = 'Готово';
        edit.setAttribute('aria-pressed','true');
        syncRows();
        refresh.observe(list, {childList:true, subtree:true, attributeFilter:['hidden','style','data-unread-count']});
    };
    matchMedia('(max-width:767.98px)').addEventListener('change', () => {
        if (!mobile.active()) exit();
    });
    $('#chat-folder-bar').addEventListener('click', event => {
        const button = event.target.closest('[data-remove-folder]');
        if (button && editing() && !busy()) window.removeMobileFolder(button.dataset.removeFolder);
    });
    list.addEventListener('contextmenu', event => {
        if (!editing()) return;
        event.preventDefault();
        event.stopPropagation();
    });

    const send = (action, group) => api('/contacts/list-action',
        new URLSearchParams({action, ids:group.map(id).join(',')}));
    bar.onclick = async event => {
        const action = event.target.dataset.action;
        if (!action || !editing() || busy() || (!selected.size && action !== 'read')) return;
        let group = targets();
        if (action === 'read') group = group.filter(unread);
        if (!group.length) return;
        saving = true;
        update();
        let failed = 0, unsynced = false;
        try {
            if (action === 'delete' && !await window.confirmDialog({
                title:'Удалить выбранные чаты (' + group.length + ')?',
                text:'Чаты и все их сообщения будут удалены без возможности восстановления.',
                okLabel:'Удалить', danger:true
            })) return;
            const batchSize = action === 'read' ? 900 : 1;
            for (let i = 0; i < group.length; i += batchSize) {
                const batch = group.slice(i, i + batchSize);
                try {
                    if (action === 'read') {
                        await send(action, batch);
                        for (const row of batch) {
                            row.dataset.unreadCount = '0';
                            $('.badge-unread',row)?.remove();
                        }
                    } else {
                        const result = await api('/contacts/' + id(batch[0]) + '/' + action,
                            new URLSearchParams(action === 'archive' ? {archived:'1'} : {}));
                        if (!result.ok || (action === 'archive' && !result.archived)) throw new Error();
                        unsynced ||= result.tg_synced === false;
                        batch[0].remove();
                    }
                    for (const row of batch) selected.delete(id(row));
                } catch {
                    failed += batch.length;
                    for (const row of batch) selected.add(id(row));
                }
            }
            if (failed) toast('Не удалось обработать чаты (' + failed + '). Повторите попытку.');
            else selected.clear();
            if (unsynced) toast('Не все изменения синхронизированы с Telegram');
            window._refreshFolders();
            window.refreshContactsNow();
        } finally {
            saving = false;
            edit.disabled = false;
            syncRows();
        }
    };

    // Reorder only the visible pinned slots. The server preserves other folders' positions.
    const pins = () => rows().filter(row => visible(row) && row.dataset.pinned === '1');
    async function move(group, from, to) {
        if (from === to || to < 0 || to >= group.length) return;
        const ordered = group.slice();
        ordered.splice(to, 0, ordered.splice(from,1)[0]);
        const place = (before, after) => {
            const slots = before.map(row => {
                const marker = document.createComment('');
                row.replaceWith(marker);
                return marker;
            });
            slots.forEach((slot,i) => slot.replaceWith(after[i]));
        };
        saving = true;
        update();
        place(group,ordered);
        try { await send('order', ordered); }
        catch {
            place(ordered, group);
            toast('Не удалось сохранить порядок чатов');
        } finally {
            saving = false;
            edit.disabled = false;
            if (editing()) update();
            window.refreshContactsNow();
        }
    }
    list.addEventListener('keydown', e => {
        if (!editing() || busy()) return;
        if (e.target.matches('.contact-row') && e.key === ' ') {
            e.preventDefault();
            toggle(e.target.parentNode);
        }
        if (!e.target.matches('.mob-pin-grip') || !['ArrowUp','ArrowDown'].includes(e.key)) return;
        e.preventDefault();
        const group = pins(), from = group.indexOf(e.target.parentNode);
        move(group, from, from + (e.key === 'ArrowUp' ? -1 : 1));
        e.target.focus();
    });
    list.addEventListener('pointerdown', e => {
        if (!e.target.matches('.mob-pin-grip') || e.button || busy() || !editing()) return;
        const group = pins(), row = e.target.parentNode, from = group.indexOf(row);
        if (group.length < 2 || from < 0) return;
        e.preventDefault();
        e.target.setPointerCapture(e.pointerId);
        drag = {pointer:e.pointerId, y:e.clientY, height:row.offsetHeight, group, from, to:from};
        row.classList.add('mob-pin-moving');
        update();
    });
    list.addEventListener('pointermove', e => {
        if (drag?.pointer !== e.pointerId) return;
        const {group, from, height} = drag;
        const dy = Math.max(-from * height, Math.min(e.clientY - drag.y, (group.length - from - 1) * height));
        const to = drag.to = from + Math.round(dy / height);
        group.forEach((row,i) => {
            const offset = i === from ? dy : i > from && i <= to ? -height : i < from && i >= to ? height : 0;
            row.style.transform = 'translateY(' + offset + 'px)';
        });
    });
    function finishDrag(commit) {
        const {group, from, to} = drag;
        drag = null;
        group[from].classList.remove('mob-pin-moving');
        for (const row of group) row.style.removeProperty('transform');
        if (commit) move(group,from,to);
        update();
    }
    for (const name of ['pointerup','pointercancel','lostpointercapture']) {
        list.addEventListener(name, e => {
            if (drag?.pointer === e.pointerId) finishDrag(name === 'pointerup');
        });
    }
})();
