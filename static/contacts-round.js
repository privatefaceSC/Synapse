// Pointer capture and mode selection are shared with contacts-voice.js.
(() => {
    'use strict';
    const LIMIT = 60000;
    const SIZE = 384;
    const FPS = 25;
    const icon = window.synapseIcon;
    // The local bubble and the polled server row share this client key.
    // Never persist camera frames or submit the poster as an attachment.
    const posters = new Map();
    let active = null;

    function close(d, message) {
        if (!d || d !== active) return;
        active = null;
        clearInterval(d.timer);
        clearTimeout(d.limit);
        cancelAnimationFrame(d.frame);
        if (d.recorder?.state === 'recording') d.recorder.stop();
        d.camera?.stop();
        d.capture?.stop();
        d.mic?.stop();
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
        d.flip.disabled = true;
        d.recorder.stop();
    }

    function lock(d) {
        d.locked = true;
        d.form.classList.add('voice-locked');
        d.send.disabled = !d.recorder;
    }

    function cameraOptions(facingMode) {
        return {facingMode, width: {ideal: 640}, height: {ideal: 640}, frameRate: {ideal: FPS}};
    }

    async function showCamera(d, camera, facing) {
        d.camera = camera;
        d.facing = camera.getSettings?.().facingMode || facing;
        camera.onended = () => {
            if (!d.switching && camera === d.camera) d.interrupted();
        };
        d.video.muted = true;
        d.video.srcObject = new MediaStream([camera]);
        await d.video.play();
        d.stage.classList.toggle('front', d.facing === 'user');
        d.flip.setAttribute('aria-label', d.facing === 'user'
            ? 'Включить заднюю камеру' : 'Включить переднюю камеру');
    }

    // Keep the same video and microphone tracks on the recorder throughout
    // a camera switch. Replacing a recorded track ends the file in MediaRecorder.
    function captureSquare(d) {
        const canvas = document.createElement('canvas');
        canvas.width = canvas.height = SIZE;
        const ctx = canvas.getContext('2d', {alpha: false});
        if (!ctx) return;
        d.capture = canvas.captureStream?.(FPS).getVideoTracks()[0];
        let next = 0;
        function paint(now) {
            const v = d.video;
            if (v.readyState >= 2 && v.videoWidth && v.videoHeight && !d.switching && now >= next) {
                // Re-read dimensions after device rotation and center-crop
                // like the preview. Mirror only the front camera.
                const w = v.videoWidth, h = v.videoHeight, edge = Math.min(w, h);
                const front = d.capture && d.facing === 'user';
                ctx.setTransform(front ? -1 : 1, 0, 0, 1, front ? SIZE : 0, 0);
                ctx.drawImage(v, (w - edge) / 2, (h - edge) / 2, edge, edge, 0, 0, SIZE, SIZE);
                if (d.poster === undefined && d.recorder?.state === 'recording') {
                    try { d.poster = canvas.toDataURL('image/jpeg', .75); }
                    catch (_) { d.poster = null; }
                }
                next = Math.max(next + 1000 / FPS, now);
            }
            if (d.capture || d.poster === undefined) d.frame = requestAnimationFrame(paint);
        }
        paint(performance.now());
    }

    async function switchCamera(d) {
        if (d !== active || !d.capture || d.switching || d.sending) return;
        const previous = d.facing;
        const target = previous === 'user' ? 'environment' : 'user';
        d.switching = d.flip.disabled = true;
        d.stage.classList.add('switching');
        // Some phones only allow one camera to be open. The canvas retains
        // the last frame while we reopen the camera without touching audio.
        d.camera.stop();
        async function open(facing) {
            const stream = await navigator.mediaDevices.getUserMedia({
                audio: false, video: cameraOptions(facing === target ? {exact: facing} : facing),
            });
            if (active !== d || d.sending) {
                stream.getTracks().forEach(track => track.stop());
                return;
            }
            await showCamera(d, stream.getVideoTracks()[0], facing);
        }
        try {
            await open(target);
        } catch (_) {
            if (active !== d || d.sending) return;
            d.camera.stop();
            try {
                await open(previous);
                if (active === d) window.mobileChats?.toast('Вторая камера недоступна.');
            } catch (_) {
                if (!d.sending) d.interrupted();
            }
        } finally {
            d.switching = false;
            d.flip.disabled = d.sending;
            d.stage.classList.remove('switching');
        }
    }

    async function record(d) {
        try {
            const stream = await navigator.mediaDevices.getUserMedia({
                audio: {channelCount: 1},
                video: cameraOptions('user'),
            });
            if (active !== d) {
                stream.getTracks().forEach(track => track.stop());
                return;
            }
            const interrupted = d.interrupted = () => close(d, 'Запись кружка прервалась. Попробуйте ещё раз.');
            d.mic = stream.getAudioTracks()[0];
            d.mic.onended = interrupted;
            await showCamera(d, stream.getVideoTracks()[0], 'user');
            if (active !== d) return;
            if (!d.form.isConnected) return close(d);
            const mimeType = ['video/mp4', 'video/webm;codecs=vp8,opus', 'video/webm']
                .find(type => MediaRecorder.isTypeSupported?.(type));
            const options = {...(mimeType ? {mimeType} : {}), videoBitsPerSecond: 1000000};
            try {
                captureSquare(d);
                if (d.capture) {
                    d.recorder = new MediaRecorder(new MediaStream([d.capture, d.mic]), options);
                    d.recorder.start();
                    d.flip.hidden = false;
                }
            } catch (_) {
                cancelAnimationFrame(d.frame);
                d.capture?.stop();
                d.capture = null;
            }
            if (!d.capture) {
                // Older browsers can still record a single camera directly.
                d.stage.classList.remove('front');
                d.recorder = new MediaRecorder(stream, options);
                d.recorder.start();
            }
            const recorder = d.recorder;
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
                    const key = window.__skillwoodMakeClientSendKey('round');
                    if (d.poster?.startsWith('data:image/jpeg') && d.poster.length <= 192 * 1024) {
                        posters.set(key, {src:d.poster, time:d.time.textContent});
                        if (posters.size > 8) posters.delete(posters.keys().next().value);
                    }
                    window.__skillwoodQueueVoiceUpload(d.form, blob, key);
                }
            };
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
            + '<button type="button" class="round-flip" hidden aria-label="Сменить камеру">'
            + '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"'
            + ' stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            + '<path d="M4 6h3l2-2.5h6L17 6h3a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2Z"/>'
            + '<path d="M8 11a4.5 4.5 0 0 1 8 0m0-2.5V11h-2.5M16 15a4.5 4.5 0 0 1-8 0m0 2.5V15h2.5"/></svg></button>'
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
            send: panel.querySelector('.primary'), flip: stage.querySelector('.round-flip'),
        };
        d.flip.onclick = () => switchCamera(d);
        d.video.ondblclick = () => switchCamera(d);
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
        poster(wrap) {
            const row = wrap.closest('.bubble-row.outgoing');
            return row && !wrap.closest('.deleted') && posters.get(row.dataset.clientSendKey);
        },
        start, move,
        end() { if (active && !active.locked) send(active); },
        cancel() { close(active); },
    };
    document.addEventListener('visibilitychange', () => {
        if (document.hidden && active) window.__skillwoodCancelVoiceDraft();
    });
})();
