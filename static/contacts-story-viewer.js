/* Keep the list mounted under a modal. Only the displayed media can advance
   progress or mark a story as read, even if an earlier download finishes late. */
(() => {
    'use strict';
    const m = window.mobileChats;
    const {icon, api} = m;
    const photoDuration = 6000;
    const heart = '<svg class="ui-icon" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 21S2 15 2 8.6C2 2.8 9 1 12 6c3-5 10-3.2 10 2.6C22 15 12 21 12 21Z"/></svg>';
    const compact = new Intl.NumberFormat('ru', {notation:'compact', maximumFractionDigits:1});

    function age(date) {
        const minutes = Math.floor((Date.now() / 1000 - date) / 60);
        if (minutes < 1) return 'только что';
        if (minutes < 60) return minutes + ' мин.';
        return Math.floor(minutes / 60) + ' ч.';
    }

    m.showStories = function (groups, authorIndex = 0) {
        if (!groups[authorIndex]?.items.length || document.querySelector('#story-viewer')) return;
        const dialog = document.createElement('dialog');
        dialog.id = 'story-viewer';
        dialog.setAttribute('aria-label', 'Истории Telegram');
        dialog.innerHTML = `
            <div class="sv-pages"><div class="sv-stage">
                <div class="sv-media"></div>
                <div class="sv-top">
                    <div class="sv-bars"></div>
                    <div class="sv-row">
                        <div class="sv-avatar"></div>
                        <div class="sv-meta" aria-live="polite">
                            <strong></strong><div><span class="sv-from">${icon('refresh')} <b></b> · </span><time></time></div>
                        </div>
                        <button class="sv-menu" aria-label="Меню истории" aria-expanded="false">${icon('more-horizontal')}</button>
                        <button class="sv-close" aria-label="Закрыть истории" autofocus>${icon('close')}</button>
                    </div>
                </div>
                <div class="sv-options" hidden>
                    <button class="sv-pause"></button>
                    <button class="sv-copy">${icon('link')} Копировать ссылку</button>
                </div>
                <div class="sv-spinner" aria-label="Загрузка"></div>
                <button class="sv-resume" hidden aria-label="Воспроизвести">${icon('play')}</button>
                <button class="sv-retry" hidden>${icon('refresh')} Повторить загрузку</button>
                <div class="sv-note" role="status" hidden></div>
                <div class="sv-bottom"><div class="sv-caption"></div><strong class="sv-source"></strong></div>
            </div><div class="sv-adjacent" aria-hidden="true" hidden></div></div>
            <div class="sv-actions">
                <span class="sv-views">${icon('eye')}<span></span></span>
                <button class="sv-sound"></button>
                <button class="sv-share" aria-label="Переслать">${icon('forward')}</button>
                <button class="sv-heart" aria-label="Нравится">${heart}<span></span></button>
            </div>`;
        const find = name => dialog.querySelector('.sv-' + name);
        const stage = find('stage'), media = find('media'), bars = find('bars');
        const adjacent = find('adjacent');
        const reduced = matchMedia('(prefers-reduced-motion: reduce)');
        const options = find('options'), sound = find('sound'), like = find('heart');
        const read = new Set(), reacting = new Set();
        let group, item, index, active, video, fill, frame, lastTick, elapsed, press;
        let ready, paused, sharing, noteTimer, turn, muted = true;

        function note(message) {
            clearTimeout(noteTimer);
            find('note').textContent = message;
            find('note').hidden = false;
            noteTimer = setTimeout(() => find('note').hidden = true, 2500);
        }

        function stopMedia() {
            cancelAnimationFrame(frame);
            active = null;
            if (video) video.pause();
            video = null;
        }

        function close() {
            resetDrag();
            stopMedia();
            clearTimeout(noteTimer);
            document.removeEventListener('visibilitychange', playback);
            window.removeEventListener('pagehide', close);
            dialog.close();
            dialog.remove();
        }

        function neighbour(direction) {
            const next = index + direction;
            if (group.items[next]) return [authorIndex,next];
            const author = authorIndex + direction;
            const other = groups[author];
            if (!other) return null;
            // Swiping back and forth must visit adjacent pages, even if a
            // previous swipe already marked the first one as read.
            return [author,direction > 0 ? 0 : other.items.length-1];
        }

        function advance(direction) {
            const target = neighbour(direction);
            if (target && target[0] > authorIndex) show(target[0]);
            else if (target) show(...target);
            else if (direction > 0) close();
            else show(0, 0);
        }

        function markRead() {
            const key = group.peer + '/' + item.id;
            if (!read.has(key)) {
                read.add(key);
                group.read = Math.max(group.read || 0, item.id);
                document.dispatchEvent(new CustomEvent('synapse:story-read', {
                    detail:{peer:group.peer, id:item.id}
                }));
                api(item.url, new URLSearchParams({action:'read'})).catch(() => {
                    read.delete(key);
                    if (dialog.open) note('Не удалось передать отметку о просмотре в Telegram');
                });
            }
        }

        function tick(now) {
            elapsed += Math.max(0, now - lastTick);
            lastTick = now;
            const fraction = video ? video.currentTime / video.duration || 0 : elapsed / photoDuration;
            fill.style.transform = 'scaleX(' + Math.min(1, fraction) + ')';
            if (!video && fraction >= 1) return advance(1);
            frame = requestAnimationFrame(tick);
        }

        function playback() {
            cancelAnimationFrame(frame);
            find('resume').hidden = !paused || !options.hidden;
            if (paused || press || turn || !options.hidden || sharing || document.hidden) {
                video?.pause();
                return;
            }
            if (video?.paused && !video.ended) {
                const current = video;
                current.play().catch(error => {
                    if (current !== video || error.name !== 'NotAllowedError') return;
                    paused = true;
                    playback();
                });
            }
            if (!ready) return;
            markRead();
            lastTick = performance.now();
            frame = requestAnimationFrame(tick);
        }

        function updateLike() {
            like.disabled = reacting.has(item);
            like.setAttribute('aria-pressed', String(!!item.reaction));
            like.querySelector('span').textContent = item.reactions == null ? '' : compact.format(item.reactions);
        }

        function updateSound() {
            sound.hidden = !video;
            sound.textContent = muted ? 'Без звука' : 'Со звуком';
            sound.setAttribute('aria-label', muted ? 'Включить звук' : 'Выключить звук');
            if (video) video.muted = muted;
        }

        function show(author, position) {
            if (!groups[author]) return close();
            resetDrag();
            stopMedia();
            authorIndex = author;
            group = groups[author];
            index = position ?? Math.max(0, group.items.findIndex(s => s.id > group.read));
            item = group.items[index];
            paused = ready = false;
            elapsed = 0;
            options.hidden = find('retry').hidden = find('note').hidden = true;
            find('menu').setAttribute('aria-expanded', 'false');
            find('spinner').hidden = false;
            find('meta strong').textContent = group.name;
            find('meta time').textContent = age(item.date);
            find('from').hidden = !item.source;
            find('from b').textContent = find('source').textContent = item.source || '';
            find('caption').textContent = item.caption || '';
            find('caption').scrollTop = 0;
            const avatar = find('avatar');
            avatar.textContent = Array.from(group.name)[0] || '•';
            if (group.avatar) {
                const photo = new Image();
                photo.alt = '';
                photo.onerror = () => photo.remove();
                photo.src = group.avatar;
                avatar.append(photo);
            }
            bars.innerHTML = '<div><i></i></div>'.repeat(group.items.length);
            fill = bars.children[index].firstChild;
            for (let i = 0; i < index; i++) bars.children[i].firstChild.style.transform = 'scaleX(1)';
            find('views').hidden = item.views == null;
            find('views span').textContent = item.views == null ? '' : compact.format(item.views);
            find('share').hidden = find('copy').hidden = !item.share;
            like.hidden = item.canReact === false;
            updateLike();

            const node = item.kind === 'video' ? document.createElement('video') : new Image();
            active = node;
            // The outgoing frame stays in place until the preview or the next full frame is available.
            if (item.preview) {
                const preview = new Image();
                preview.className = 'sv-preview';
                preview.onload = () => {
                    if (active !== node || ready) return;
                    for (const old of [...media.children]) if (old !== node) old.remove();
                    media.prepend(preview);
                };
                preview.src = 'data:image/jpeg;base64,' + item.preview;
            }
            function reveal() {
                if (active !== node || ready) return;
                ready = true;
                for (const old of [...media.children]) if (old !== node) old.remove();
                node.className = '';
                find('spinner').hidden = true;
                playback();
            }
            node.onerror = () => {
                if (active !== node) return;
                stopMedia();
                media.replaceChildren();
                find('spinner').hidden = find('resume').hidden = true;
                find('retry').hidden = false;
            };
            if (item.kind === 'video') {
                video = node;
                video.playsInline = true;
                video.preload = 'auto';
                video.onloadeddata = reveal;
                video.onended = () => { if (active === node) advance(1); };
            } else {
                node.alt = item.caption || group.name;
                node.onload = reveal;
            }
            updateSound();
            for (const pending of media.querySelectorAll('.sv-pending')) pending.remove();
            node.className = 'sv-pending';
            media.append(node);
            node.src = item.url;
            playback();
        }

        function menu(open) {
            options.hidden = !open;
            find('menu').setAttribute('aria-expanded', String(open));
            find('pause').innerHTML = paused ? icon('play') + ' Продолжить' : icon('pause') + ' Пауза';
            playback();
        }

        async function share(copy) {
            if (!item.share) return;
            sharing = true;
            menu(false);
            try {
                if (!copy && navigator.share) await navigator.share({title:group.name, url:item.share});
                else {
                    await navigator.clipboard.writeText(item.share);
                    note('Ссылка скопирована');
                }
            } catch (error) {
                if (error.name !== 'AbortError') note('Не удалось поделиться историей');
            } finally {
                sharing = false;
                if (dialog.open) playback();
            }
        }

        like.onclick = async () => {
            const target = item;
            const on = !target.reaction;
            reacting.add(target);
            updateLike();
            try {
                await api(target.url, new URLSearchParams({action:'heart', on:on ? '1' : '0'}));
                target.reaction = on ? '❤' : null;
                if (target.reactions != null) target.reactions = Math.max(0, target.reactions + (on ? 1 : -1));
            } catch {
                if (dialog.open) note('Не удалось отправить реакцию');
            } finally {
                reacting.delete(target);
                if (target === item) updateLike();
            }
        };
        sound.onclick = () => { muted = !muted; updateSound(); };
        find('menu').onclick = () => menu(options.hidden);
        find('share').onclick = () => share(false);
        find('copy').onclick = () => share(true);
        find('close').onclick = close;
        find('retry').onclick = () => show(authorIndex, index);
        find('pause').onclick = find('resume').onclick = () => { paused = !paused; menu(false); };
        // On desktop the dialog is a centered card; the native backdrop is
        // outside that card and should dismiss it without changing mobile taps.
        dialog.addEventListener('click', event => {
            if (!m.active() && event.target === dialog) close();
        });
        function resetDrag() {
            clearTimeout(turn);
            turn = press = null;
            stage.style.transform = adjacent.style.transform = '';
            stage.style.transition = adjacent.style.transition = '';
            adjacent.hidden = true;
            adjacent.replaceChildren();
        }

        // The neighbouring page uses the supplied thumbnail only. A drag
        // which returns to its origin must never fetch or mark another story.
        function slide(dx) {
            const direction = dx < 0 ? 1 : -1;
            if (press.direction !== direction) {
                press.direction = direction;
                press.target = neighbour(direction);
                adjacent.hidden = !press.target || reduced.matches;
                adjacent.replaceChildren();
                if (!adjacent.hidden) {
                    const [author,position] = press.target;
                    const next = groups[author].items[position];
                    if (next.preview) {
                        const photo = new Image();
                        photo.className = 'sv-preview';
                        photo.src = 'data:image/jpeg;base64,' + next.preview;
                        adjacent.append(photo);
                    }
                    const name = document.createElement('strong');
                    name.textContent = groups[author].name;
                    adjacent.append(name);
                }
            }
            if (reduced.matches) return;
            const offset = press.target ? dx : .16*dx;
            stage.style.transform = 'translate3d('+offset+'px,0,0)';
            adjacent.style.transform = 'translate3d('+(offset+direction*(stage.clientWidth+6))+'px,0,0)';
        }
        function finishSlide(commit) {
            const target = commit && press.target;
            const offset = press.direction * (stage.clientWidth+6);
            press = null;
            if (!reduced.matches) {
                stage.style.transition = adjacent.style.transition = 'transform 180ms ease-out';
                stage.style.transform = 'translate3d('+(target ? -offset : 0)+'px,0,0)';
                adjacent.style.transform = 'translate3d('+(target ? 0 : offset)+'px,0,0)';
            }
            turn = setTimeout(() => {
                if (target) {
                    media.replaceChildren();
                    show(...target);
                } else {
                    resetDrag();
                    playback();
                }
            },reduced.matches ? 0 : 180);
        }
        stage.oncontextmenu = e => e.preventDefault();
        stage.onpointerdown = e => {
            if (turn || !e.isPrimary || e.button !== 0 || e.target.closest('button,.sv-caption')) return;
            if (!options.hidden) return menu(false);
            stage.setPointerCapture(e.pointerId);
            press = {id:e.pointerId, x:e.clientX, y:e.clientY, time:e.timeStamp};
            playback();
        };
        stage.onpointermove = e => {
            if (press?.id !== e.pointerId) return;
            const dx = e.clientX - press.x, dy = e.clientY - press.y;
            if (!press.axis) {
                if (Math.hypot(dx,dy) < 8) return;
                press.axis = Math.abs(dx) > Math.abs(dy) ? 'x' : 'y';
            }
            if (press.axis === 'x') slide(dx);
        };
        stage.onpointercancel = stage.onlostpointercapture = e => {
            if (press?.id !== e.pointerId) return;
            if (press.axis === 'x') return finishSlide(false);
            press = null;
            playback();
        };
        stage.onpointerup = e => {
            if (press?.id !== e.pointerId) return;
            const dx = e.clientX - press.x, dy = e.clientY - press.y, duration = e.timeStamp - press.time;
            if (press.axis === 'x') {
                slide(dx);
                return finishSlide(Math.abs(dx) > Math.min(72,stage.clientWidth*.17) ||
                    (Math.abs(dx) > 24 && Math.abs(dx)/Math.max(1,duration) > .42));
            }
            press = null;
            if (dy > 90) return close();
            else if (duration < 250 && Math.hypot(dx, dy) < 14) {
                const bounds = stage.getBoundingClientRect();
                return advance(e.clientX < bounds.left + bounds.width / 2 ? -1 : 1);
            }
            playback();
        };
        dialog.onkeydown = e => {
            e.stopPropagation();
            if (e.key === 'ArrowRight') advance(1);
            if (e.key === 'ArrowLeft') advance(-1);
        };
        dialog.oncancel = e => { e.preventDefault(); options.hidden ? close() : menu(false); };
        window.addEventListener('pagehide', close);
        document.addEventListener('visibilitychange', playback);
        m.player?.current()?.media.pause();
        document.body.append(dialog);
        dialog.showModal();
        show(authorIndex);
    };
})();
