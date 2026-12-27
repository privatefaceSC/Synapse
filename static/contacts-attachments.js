/* Safari grants access to individual files only after a user-initiated pick.
   Keep the last picks in this page's memory. URLs live only while the sheet is open. */
(() => {
    'use strict';
    const recent = {gallery: [], file: []};
    const icon = window.synapseIcon;
    const mobile = () => matchMedia('(max-width:767.98px), (pointer:coarse)').matches;
    const appleTouch = /iPhone|iPad|iPod/.test(navigator.userAgent) ||
        (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);

    function open(form, attach) {
        if (document.querySelector('.attachment-sheet')) return;
        const dialog = document.createElement('dialog');
        dialog.className = 'attachment-sheet';
        dialog.setAttribute('aria-label', 'Вложения');
        dialog.innerHTML = `
            <section class="att-panel">
                <div class="att-head">
                    <button type="button" class="att-close" aria-label="Закрыть">${icon('close')}</button>
                    <button type="button" class="att-title" aria-expanded="false">Недавние</button>
                </div>
                <div class="att-scroll">
                    <div class="att-items"></div>
                    <p class="att-hint">Здесь появятся выбранные фото и видео</p>
                </div>
                <div class="att-footer">
                    <button type="button" data-mode="gallery">${icon('image')}Галерея</button>
                    <button type="button" data-mode="file">${icon('file')}Файл</button>
                    <button type="button" class="att-next" hidden aria-live="polite"></button>
                </div>
                <input hidden type="file" data-source="camera" accept="image/*,video/*" capture="environment">
                <input hidden type="file" data-source="gallery" accept="image/*,video/*" multiple>
                <input hidden type="file" data-source="file" multiple>
            </section>`;
        const get = selector => dialog.querySelector(selector);
        const panel = get('.att-panel'), scroll = get('.att-scroll'), grid = get('.att-items');
        const title = get('.att-title'), next = get('.att-next');
        const selected = new Set(), urls = new Map();
        let mode = 'gallery', expanded = false, direct = false;
        const camera = '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M4 6h3l2-3h6l2 3h3a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2Z"/><circle cx="12" cy="13" r="4"/></svg>';

        function close() {
            window.removeEventListener('popstate', close);
            dialog.close();
            dialog.remove();
            for (const url of urls.values()) URL.revokeObjectURL(url);
        }
        function snap(full) {
            expanded = full;
            panel.style.height = '';
            panel.classList.toggle('att-full', full);
            title.setAttribute('aria-expanded', full);
        }
        function update() {
            const order = new Map(Array.from(selected, (file, i) => [file, i + 1]));
            for (const cell of grid.querySelectorAll('[data-index]')) {
                const num = order.get(recent[mode][cell.dataset.index]);
                cell.setAttribute('aria-pressed', !!num);
                cell.querySelector('b').textContent = num || '';
            }
            next.hidden = !selected.size;
            next.textContent = 'Далее · ' + selected.size;
        }
        function render() {
            dialog.dataset.mode = mode;
            for (const tab of dialog.querySelectorAll('[data-mode]')) {
                tab.setAttribute('aria-pressed', tab.dataset.mode === mode);
            }
            grid.innerHTML = mode === 'gallery'
                ? `<button type="button" data-pick="camera">${camera}Камера</button>
                   <button type="button" data-pick="gallery">${icon('image')}Выбрать фото и видео</button>`
                : `<button type="button" data-pick="file">${icon('folder-open')}Выбрать файлы</button>`;
            const hint = get('.att-hint');
            hint.hidden = recent[mode].length > 0;
            hint.textContent = mode === 'gallery' ? 'Здесь видны только выбранные вами фото и видео'
                : 'Здесь появятся выбранные файлы';
            recent[mode].forEach((file, i) => {
                const cell = document.createElement('button');
                cell.type = 'button';
                cell.dataset.index = i;
                cell.setAttribute('aria-label', file.name);
                cell.innerHTML = icon('file') + '<span></span><b></b>';
                cell.querySelector('span').textContent = file.name;
                if (mode === 'gallery') {
                    const video = file.type.startsWith('video/');
                    const item = document.createElement(video ? 'video' : 'img');
                    if (!urls.has(file)) urls.set(file, URL.createObjectURL(file));
                    if (video) {
                        item.muted = item.playsInline = true;
                        item.preload = 'metadata';
                        cell.insertAdjacentHTML('beforeend', icon('play', 'att-video'));
                    } else {
                        item.alt = '';
                        item.loading = 'lazy';
                    }
                    item.onerror = () => item.remove();
                    item.src = urls.get(file) + (video ? '#t=0.1' : '');
                    cell.append(item);
                }
                grid.append(cell);
            });
            update();
        }
        function confirm() {
            close();
            if (form.isConnected && form.dataset.sending !== '1') attach([...selected]);
        }
        dialog.onchange = event => {
            const input = event.target;
            if (!dialog.open || !input.files?.length) return;
            const files = Array.from(input.files);
            input.value = '';
            files.forEach(file => selected.add(file));
            recent[mode].unshift(...files);
            if (direct && input.dataset.source === 'gallery') return confirm();
            render();
            scroll.scrollTop = 0;
            snap(true);
        };
        dialog.onclick = event => {
            const btn = event.target.closest('button');
            if (event.target === dialog || btn === get('.att-close')) return close();
            if (!btn) return;
            if (btn === title) return snap(!expanded);
            direct = false;
            if (btn === next) return confirm();
            if (btn.dataset.pick) {
                get(`[data-source="${btn.dataset.pick}"]`).click();
            } else if (btn.dataset.mode) {
                mode = btn.dataset.mode;
                render();
                scroll.scrollTop = 0;
            } else if (btn.hasAttribute('data-index')) {
                const file = recent[mode][btn.dataset.index];
                if (!selected.delete(file)) selected.add(file);
                update();
            }
        };
        // Do not let Escape cancel a photo draft beneath this sheet.
        dialog.onkeydown = event => event.stopPropagation();
        dialog.oncancel = event => {
            if (event.target !== dialog) return;
            event.preventDefault();
            close();
        };
        dialog.onclose = () => {
            for (const list of Object.values(recent)) list.splice(36);
        };
        window.addEventListener('popstate', close);

        // Let Safari scroll natively after expansion, except for a pull at the top.
        let drag;
        panel.addEventListener('touchstart', event => {
            drag = event.touches.length === 1 && !event.target.closest('.att-footer')
                ? {y:event.touches[0].clientY, height:panel.offsetHeight, grid:scroll.contains(event.target)}
                : null;
        }, {passive:true});
        panel.addEventListener('touchmove', event => {
            if (!drag || event.touches.length !== 1) return;
            const dy = drag.y - event.touches[0].clientY;
            if (!drag.moving && drag.grid && expanded && (dy > 0 || scroll.scrollTop > 0)) {
                drag = null;
                return;
            }
            if (event.cancelable) event.preventDefault();
            if (Math.abs(dy) < 4 && !drag.moving) return;
            drag.moving = true;
            drag.dy = dy;
            panel.classList.add('att-drag');
            const height = drag.height + dy;
            panel.style.height = Math.max(0, height) + 'px';
            if (drag.grid) scroll.scrollTop = Math.max(0, height - panel.offsetHeight);
        }, {passive:false});
        function finish(event) {
            const gesture = drag;
            drag = null;
            if (!gesture?.moving) return;
            panel.classList.remove('att-drag');
            if (event.type === 'touchcancel') return snap(expanded);
            if (event.cancelable) event.preventDefault();
            if (gesture.dy < -Math.min(96, gesture.height * .27)) return close();
            snap(Math.abs(gesture.dy) < 25 ? expanded : gesture.dy > 0);
        }
        panel.addEventListener('touchend', finish, {passive:false});
        panel.addEventListener('touchcancel', finish);
        render();
        document.body.append(dialog);
        dialog.showModal();
        if (appleTouch) {
            // Stay inside the paperclip's user activation. Cancelling leaves
            // the sheet available for documents, camera and recent picks.
            const picker = get('[data-source="gallery"]');
            direct = true;
            picker.oncancel = () => { direct = false; };
            picker.click();
        }
    }
    window.contactsAttachments = {mobile, open};
})();
