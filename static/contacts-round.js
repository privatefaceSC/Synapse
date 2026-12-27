// Pointer capture and mode selection are shared with contacts-voice.js.
(() => {
    'use strict';
    const LIMIT = 60000;
    const icon = window.synapseIcon;
    let active = null;

    function close(d, message) {
        if (!d || d !== active) return;
        active = null;
        clearInterval(d.timer);
        clearTimeout(d.limit);
        if (d.recorder?.state === 'recording') d.recorder.stop();
        d.stream?.getTracks().forEach(track => track.stop());
        d.video.srcObject = null;
        d.stage.remove();
        d.panel.remove();
        d.feed.classList.remove('round-recording');
        d.form.classList.remove('voice-active', 'voice-locked');
        d.button.classList.remove('recording');
        d.button.style.removeProperty('--dx');
        d.button.style.removeProperty('--dy');
        if (d.recorder) window.__skillwoodClearOutgoingActivity?.();
        if (message) window.mobileChats?.toast(message);
    }

    function send(d) {
        if (d !== active || d.sending) return;
        // A release during the permission prompt must never send a late take.
        if (d.recorder?.state !== 'recording') return close(d);
        d.sending = true;
        d.send.disabled = true;
        d.recorder.stop();
    }

    function lock(d) {
        d.locked = true;
        d.form.classList.add('voice-locked');
        d.send.disabled = !d.recorder;
    }

    async function record(d) {
        try {
            const stream = await navigator.mediaDevices.getUserMedia({
                audio: {channelCount: 1},
                video: {facingMode: 'user', width: {ideal: 640}, height: {ideal: 640}, frameRate: {ideal: 25}},
            });
            if (active !== d) {
                stream.getTracks().forEach(track => track.stop());
                return;
            }
            d.stream = stream;
            const interrupted = () => close(d, 'Запись кружка прервалась. Попробуйте ещё раз.');
            stream.getTracks().forEach(track => track.onended = interrupted);
            d.video.muted = true;
            d.video.srcObject = stream;
            await d.video.play();
            if (active !== d) return;
            if (!d.form.isConnected) return close(d);
            const mimeType = ['video/mp4', 'video/webm;codecs=vp8,opus', 'video/webm']
                .find(type => MediaRecorder.isTypeSupported?.(type));
            const recorder = d.recorder = new MediaRecorder(stream, {
                ...(mimeType ? {mimeType} : {}), videoBitsPerSecond: 1000000,
            });
            const parts = [];
            recorder.ondataavailable = e => { if (e.data.size) parts.push(e.data); };
            recorder.onerror = interrupted;
            recorder.onstop = () => {
                if (active !== d) return;
                if (!d.sending || !parts.length) return interrupted();
                const blob = new Blob(parts, {type: recorder.mimeType || parts[0].type || mimeType});
                if (!blob.type.startsWith('video/')) return interrupted();
                close(d);
                if (d.form.isConnected) {
                    window.__skillwoodQueueVoiceUpload(d.form, blob, window.__skillwoodMakeClientSendKey('round'));
                }
            };
            recorder.start();
            d.send.disabled = false;
            d.stage.classList.add('started');
            const start = performance.now();
            d.limit = setTimeout(() => send(d), LIMIT);
            d.timer = setInterval(() => {
                if (!d.form.isConnected) return close(d);
                const elapsed = Math.min(LIMIT, performance.now() - start);
                const seconds = Math.floor(elapsed / 1000);
                d.time.textContent = Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0');
                d.stage.style.setProperty('--progress', 100 * elapsed / LIMIT + '%');
            }, 100);
            window.__skillwoodSetOutgoingActivity?.('recording_video_note', true);
        } catch (_) {
            close(d, 'Не удалось записать кружок. Проверьте доступ к камере и микрофону.');
        }
    }

    function start(button, event) {
        const form = button.closest('#composer');
        const feed = form?.closest('#feed');
        if (active || !feed?.isConnected || form.classList.contains('has-text')) return;
        if (!window.MediaRecorder || !navigator.mediaDevices?.getUserMedia) {
            window.mobileChats?.toast('Запись кружков недоступна в этом браузере.');
            return;
        }
        const stage = document.createElement('div');
        stage.className = 'round-stage';
        stage.innerHTML = '<div class="round-ring"><video playsinline muted autoplay></video></div>'
            + '<span role="status">Включаем камеру…</span>';
        const panel = document.createElement('div');
        panel.className = 'voice-rec-panel round-controls';
        panel.innerHTML = '<span class="voice-rec-dot"></span><span class="voice-rec-time">0:00</span>'
            + '<button type="button" class="voice-action danger" aria-label="Отменить запись">'
            + icon('trash') + '</button><span class="voice-rec-hint">‹ Сдвиньте влево</span>'
            + '<button type="button" class="voice-action" data-voice-action="lock" aria-label="Вверх для фиксации">'
            + icon('lock') + '</button><button type="button" class="voice-action primary" disabled'
            + ' aria-label="Отправить кружок">' + icon('send') + '</button>';
        const d = active = {
            form, feed, button, stage, panel, x: event.clientX, y: event.clientY,
            time: panel.querySelector('.voice-rec-time'), video: stage.querySelector('video'),
            send: panel.querySelector('.primary'),
        };
        panel.querySelector('.danger').onclick = () => close(d);
        panel.querySelector('[data-voice-action="lock"]').onclick = () => lock(d);
        d.send.onclick = () => send(d);
        feed.classList.add('round-recording');
        feed.append(stage);
        form.classList.add('voice-active');
        form.append(panel);
        button.classList.add('recording');
        record(d);
    }

    function move(event) {
        const d = active;
        if (!d || d.locked || d.sending) return;
        const dx = Math.min(0, event.clientX - d.x);
        const dy = Math.min(0, event.clientY - d.y);
        d.button.style.setProperty('--dx', dx + 'px');
        d.button.style.setProperty('--dy', dy + 'px');
        if (dx <= -92) close(d);
        else if (dy <= -56) lock(d);
    }

    window.synapseRound = {
        get active() { return !!active; },
        start, move,
        end() { if (active && !active.locked) send(active); },
        cancel() { close(active); },
    };
    document.addEventListener('visibilitychange', () => {
        if (document.hidden && active) window.__skillwoodCancelVoiceDraft();
    });
})();
