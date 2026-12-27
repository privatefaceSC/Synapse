/* The media element survives SPA updates. A circle in the conversation only
   paints its current frame, so scrolling or replacing a row never stops audio. */
(() => {
    'use strict';
    const m = window.mobileChats;
    const {$, all, icon, active, toast} = m;
    const feed = $('#feed');
    const bar = document.createElement('div');
    bar.id = 'mob-player';
    bar.innerHTML = '<button aria-label="Воспроизвести" class="mp-toggle"></button>' +
        '<button class="mp-jump"><strong></strong><small></small></button>' +
        '<button aria-label="Скорость" class="mp-speed">1×</button>' +
        '<button aria-label="Закрыть плеер" class="mp-close">' + icon('close') + '</button>';
    let state, frame, speed = 1;
    const time = t => Math.floor(t/60) + ':' + String(Math.floor(t%60)).padStart(2,'0');
    const playIcon = pause => '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="' +
        (pause ? 'M5 4h5v16H5zm9 0h5v16h-5z' : 'M6 3.8q0-2 2-1l13 8.3q1.5.9 0 1.8L8 21.2q-2 1-2-1z') + '"/></svg>';
    function playing(src) {
        return state?.src === src && !state.media.paused;
    }
    function syncBar() {
        if (!state) return;
        const header = $('#feed-header');
        const inFeed = header && !$('#col-feed').classList.contains('d-none');
        const parent = inFeed ? feed : $('#col-list');
        if (bar.parentNode !== parent) {
            if (inFeed) header.after(bar);
            else $('#messenger-folders').after(bar);
        }
        const {src, media, kind, author} = state;
        $('.mp-toggle',bar).innerHTML = playIcon(!media.paused);
        $('.mp-toggle',bar).ariaLabel = media.paused ? 'Воспроизвести' : 'Пауза';
        $('.mp-jump strong',bar).textContent = author;
        $('.mp-jump small',bar).textContent = kind === 'video_note' ? 'Видеосообщение' :
            kind === 'voice' ? 'Голосовое сообщение' : 'Музыка';
        $('.mp-speed',bar).textContent = String(speed).replace('.',',') + '×';
        for (const wrap of all('.media-vnote-wrap',feed)) {
            const current = wrap.dataset.videoSrc === src;
            wrap.classList.toggle('mp-expanded',current);
            wrap.classList.toggle('mp-paused',current && media.paused);
            if (!current) $('canvas',wrap)?.remove();
        }
        for (const node of all('.mobile-voice,.mob-record')) {
            const on = playing(node.dataset.src);
            const toggle = $('.mp-icon',node);
            if (toggle) {
                toggle.innerHTML = playIcon(on);
                toggle.ariaLabel = on ? 'Пауза' : 'Воспроизвести';
            }
        }
        progress();
    }
    function progress() {
        if (!state) return;
        const {src,media} = state;
        const pct = media.duration ? media.currentTime / media.duration * 100 : 0;
        bar.style.setProperty('--pos',pct+'%');
        const wrap = $('.mp-expanded',feed);
        if (wrap) {
            wrap.style.setProperty('--pos',pct+'%');
            wrap.dataset.time = time(media.currentTime);
        }
        for (const node of all('.mobile-voice')) {
            if (node.dataset.src !== src) continue;
            node.style.setProperty('--pos',pct+'%');
            $('small',node).textContent = time(media.currentTime);
        }
    }
    function videoFrame() {
        if (!state || state.kind !== 'video_note') return;
        const {media} = state;
        const wrap = $('.mp-expanded',feed);
        if (wrap && media.readyState >= 2 && wrap.offsetWidth) {
            let canvas = $('canvas',wrap);
            if (!canvas) {
                canvas = document.createElement('canvas');
                canvas.width = canvas.height = Math.min(800,media.videoWidth);
                wrap.append(canvas);
            }
            canvas.getContext('2d').drawImage(media,0,0,canvas.width,canvas.height);
        }
        if (!media.paused) frame = requestAnimationFrame(videoFrame);
    }
    function stop() {
        if (!state) return;
        const {media} = state;
        state = null;
        cancelAnimationFrame(frame);
        media.pause();
        media.removeAttribute('src');
        media.load();
        media.remove();
        bar.remove();
        all('.mp-expanded',feed).forEach(n => {
            n.classList.remove('mp-expanded','mp-paused');
            $('canvas',n)?.remove();
            n.dataset.time = n.dataset.duration || '';
        });
        all('.mobile-voice,.mob-record').forEach(node => {
            const toggle = $('.mp-icon',node);
            if (toggle) {
                toggle.innerHTML = playIcon(false);
                toggle.ariaLabel = 'Воспроизвести';
            }
            node.style.removeProperty('--pos');
            if ($('small',node) && node.dataset.duration) $('small',node).textContent = node.dataset.duration;
        });
    }
    function toggle() {
        const {media} = state;
        if (media.paused) media.play().catch(() => {
            if (state?.media === media) { stop(); toast('Не удалось воспроизвести файл'); }
        });
        else media.pause();
    }
    function play(item) {
        if (item.src === state?.src) { toggle(); return; }
        stop();
        const video = item.kind === 'video_note';
        const media = document.createElement(video ? 'video' : 'audio');
        media.playsInline = true;
        media.className = 'mp-source';
        media.src = item.src;
        media.playbackRate = speed;
        state = {...item,media};
        document.body.append(media);
        media.onplay = () => {
            if (media !== state?.media) return;
            syncBar();
            if (video) videoFrame();
        };
        media.onpause = () => {
            if (media !== state?.media) return;
            cancelAnimationFrame(frame);
            syncBar();
        };
        media.ontimeupdate = progress;
        media.onended = () => { if (state?.media === media) stop(); };
        syncBar();
        toggle();
        if (video) {
            const wrap = $('.mp-expanded',feed);
            setTimeout(() => wrap?.scrollIntoView({block:'center',behavior:'smooth'}),260);
        }
    }
    $('.mp-toggle',bar).onclick = toggle;
    $('.mp-close',bar).onclick = stop;
    $('.mp-speed',bar).onclick = () => {
        speed = speed === 1 ? 1.5 : speed === 1.5 ? 2 : speed === 2 ? .75 : 1;
        state.media.playbackRate = speed;
        syncBar();
    };
    $('.mp-jump',bar).onclick = () => {
        const {id, contact, messenger, topicId} = state;
        if (!window.jumpToMessage(id)) window.openContactSPA(contact,messenger,{scrollToMessageId:id,topicId});
    };
    const nearby = new IntersectionObserver(entries => {
        for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            const el = entry.target;
            nearby.unobserve(el);
            const audio = el.previousElementSibling;
            if (audio?.tagName !== 'AUDIO') continue;
            const duration = () => {
                if (!Number.isFinite(audio.duration)) return;
                el.dataset.duration = time(audio.duration);
                if (state?.src !== el.dataset.src) $('small',el).textContent = el.dataset.duration;
            };
            audio.onloadedmetadata = duration;
            audio.preload = 'metadata';
            duration();
        }
    }, {rootMargin:'90px'});
    function decorate() {
        if (!active()) return;
        let currentAdded = false;
        for (const audio of all('audio.media-audio:not([data-enhanced])',feed)) {
            audio.dataset.enhanced = '1';
            const voice = document.createElement('div');
            voice.className = 'mobile-voice';
            voice.dataset.src = audio.getAttribute('src');
            voice.dataset.kind = audio.dataset.kind;
            if (state?.src === voice.dataset.src) currentAdded = true;
            voice.innerHTML = '<button class="mp-icon" aria-label="Воспроизвести">' + playIcon(false) +
                '</button><div><button class="mp-wave" aria-label="Перемотать">' +
                Array.from({length:38},(_,k) => '<i style="height:' +
                    (4 + Math.round(16*Math.abs(Math.sin(k*2.7)*Math.sin(k*1.67)))) + 'px"></i>').join('') +
                '</button><small>–:––</small></div>';
            audio.after(voice);
            nearby.observe(voice);
        }
        if (state && (currentAdded || !bar.isConnected || $('#feed-header') && bar.parentNode !== feed ||
            state.kind === 'video_note' && all('.media-vnote-wrap:not(.mp-expanded)',feed)
                .some(el => el.dataset.videoSrc === state.src))) syncBar();
    }
    feed.addEventListener('loadedmetadata', e => {
        const wrap = e.target.closest('.media-vnote-wrap');
        if (wrap && Number.isFinite(e.target.duration)) {
            wrap.dataset.duration = time(e.target.duration);
            wrap.dataset.time = wrap.dataset.duration;
        }
    },true);
    feed.addEventListener('click', e => {
        if (!active() || e.target.closest('.selecting')) return;
        const el = e.target.closest('.mobile-voice,.media-vnote-wrap');
        if (!el) return;
        e.preventDefault();
        e.stopPropagation();
        if (el.classList.contains('load-error')) window.loadDeferredVideo(el, false);
        const row = el.closest('.bubble-row');
        const header = $('#feed-header');
        const src = el.dataset.src || el.dataset.videoSrc;
        const seek = e.target.closest('.mp-wave');
        if (!seek || state?.src !== src) play({src,kind:el.dataset.kind || 'video_note',
            id:row.dataset.messageId,contact:header.dataset.contactId,topicId:header.dataset.topicId,
            messenger:row.dataset.messenger,author:row.classList.contains('outgoing') ? 'Вы' :
                row.dataset.author || $('.fw-semibold',header).textContent});
        if (seek && state) {
            const media = state.media;
            const ratio = (e.clientX - seek.getBoundingClientRect().left) / seek.offsetWidth;
            const update = () => { if (media.duration) media.currentTime = media.duration * Math.max(0,Math.min(1,ratio)); };
            if (media.readyState) update();
            else media.addEventListener('loadedmetadata', update, {once:true});
        }
    });
    new MutationObserver(records => {
        for (const record of records) {
            for (const removed of record.removedNodes) {
                if (removed.nodeType !== 1 || removed.isConnected) continue;
                if (removed.matches('.mobile-voice')) nearby.unobserve(removed);
                all('.mobile-voice',removed).forEach(node => nearby.unobserve(node));
            }
        }
        if (records.some(r => !r.target.closest('#mob-player,.mobile-voice,.mp-expanded'))) decorate();
        if (state && !$('#feed-header') && bar.parentNode === feed) syncBar();
    }).observe(feed,{childList:true,subtree:true});
    matchMedia('(max-width:767.98px)').addEventListener('change', () => active() ? decorate() : stop());
    m.player = {play, stop, playing, playIcon, time, syncBar, current:() => state};
    decorate();
})();
