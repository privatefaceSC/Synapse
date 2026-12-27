// Shared by chat/album photos and profile pictures. Keep page zoom and scroll
// independent of the picture, including the last finger after a pinch.
window.synapsePhotoGestures = function (box, image, move, close, neighbor) {
    const mobile = matchMedia('(max-width:767.98px), (pointer:coarse)');
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    const clamp = (n, bound) => Math.min(bound, Math.max(-bound, n));
    const distance = (a,b) => Math.hypot(a.clientX-b.clientX, a.clientY-b.clientY);
    let scale = 1, x = 0, y = 0, start, pinch, dismissTimer, blocked = false;
    let slide, direction;

    function clearSlide() {
        slide?.remove();
        slide = direction = null;
    }
    // Drag both pages as a single strip. Use the adjacent preview only.
    // Restoring an original is deferred until the change is committed.
    function dragPage(dx, animate = false) {
        const delta = dx ? -Math.sign(dx) : direction;
        if (delta && delta !== direction) {
            clearSlide();
            const src = neighbor(delta);
            if (src) {
                direction = delta;
                slide = new Image();
                slide.alt = '';
                slide.style.cssText = 'position:absolute;pointer-events:none;transition:none';
                slide.className = image.className;
                slide.src = src;
                image.after(slide);
            }
        }
        const transition = animate && !reduced.matches
            ? 'transform 180ms cubic-bezier(.2,.7,.25,1)' : 'none';
        const translate = px => 'translate3d(' + px + 'px,0,0)';
        image.style.transition = transition;
        image.style.transform = translate(slide ? dx : dx * .18);
        if (slide) {
            slide.style.transition = transition;
            slide.style.transform = translate(dx + direction * (box.clientWidth + 12));
        }
    }

    function reset() {
        clearTimeout(dismissTimer);
        clearSlide();
        dismissTimer = start = pinch = null;
        x = y = 0;
        scale = 1;
        // A CSS transition here would send the incoming page sliding back
        // from the previous page's off-screen position.
        image.style.transition = mobile.matches ? 'none' : '';
        image.style.transform = '';
        box.style.backgroundColor = box.style.transition = box.style.opacity = '';
    }
    function paint(drag = 0, animate = false) {
        const transition = animate && !reduced.matches ? '180ms ease-out' : 'none';
        image.style.transition = transition;
        box.style.transition = transition;
        image.style.transform = 'translate3d('+x+'px,'+(y+drag)+'px,0) scale('+scale+')';
        const fade = Math.min(1, Math.abs(drag) / (box.clientHeight * .52));
        box.style.backgroundColor = 'rgba(0,0,0,'+(.92 * (1-fade))+')';
    }
    function pan(px, py) {
        const w = image.naturalWidth || image.offsetWidth;
        const h = image.naturalHeight || image.offsetHeight;
        const fit = Math.min(image.offsetWidth / w, image.offsetHeight / h);
        x = clamp(px, Math.max(0, (w * fit * scale - box.clientWidth) / 2));
        y = clamp(py, Math.max(0, (h * fit * scale - box.clientHeight) / 2));
        paint();
    }
    const control = e => e.target.closest('button,.lb-close,.al-close,.lb-status');
    box.addEventListener('click', e => {
        if (!mobile.matches || control(e)) return;
        const side = e.clientX / box.clientWidth;
        if (!blocked && !dismissTimer && scale === 1 && side > .28 && side < .72) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        if (!blocked && !dismissTimer && scale === 1) move(side <= .28 ? -1 : 1);
    }, true);
    box.addEventListener('pointerdown', () => { blocked = false; });
    box.addEventListener('touchstart', e => {
        if (!mobile.matches || dismissTimer || control(e)) return;
        const [a,b] = e.touches;
        if (b) {
            clearSlide();
            blocked = true;
            start = null;
            pinch = {distance:distance(a,b) || 1, scale,
                x:(a.clientX+b.clientX)/2 - box.clientWidth/2 - x,
                y:(a.clientY+b.clientY)/2 - box.clientHeight/2 - y};
            paint();
        } else {
            blocked = scale > 1;
            start = {left:a.clientX, top:a.clientY, x, y, drag:0, at:e.timeStamp};
        }
    }, {passive:true});
    box.addEventListener('touchmove', e => {
        if (!start && !pinch) return;
        if (e.cancelable) e.preventDefault();
        const [a,b] = e.touches;
        if (pinch && b) {
            scale = Math.min(5, Math.max(1, pinch.scale * distance(a,b) / pinch.distance));
            pan((a.clientX+b.clientX)/2 - box.clientWidth/2 - pinch.x * scale/pinch.scale,
                (a.clientY+b.clientY)/2 - box.clientHeight/2 - pinch.y * scale/pinch.scale);
        } else if (start && !b) {
            const dx = a.clientX-start.left, dy = a.clientY-start.top;
            if (scale > 1) return pan(start.x+dx, start.y+dy);
            if (!start.axis) {
                if (Math.hypot(dx,dy) < 7) return;
                blocked = true;
                start.axis = Math.abs(dy) > Math.abs(dx) ? 'y' : 'x';
            }
            if (start.axis === 'y') paint(start.drag = dy);
            else dragPage(start.dx = dx);
        }
    }, {passive:false});
    function finish(e) {
        if (!start && !pinch) return;
        if (blocked && e.cancelable) e.preventDefault();
        const drag = start?.drag || 0;
        const horizontal = start?.axis === 'x';
        const dx = start?.dx || 0;
        const elapsed = e.timeStamp - start?.at;
        start = pinch = null;
        if (horizontal) {
            const turn = e.type !== 'touchcancel' && direction &&
                (Math.abs(dx) > Math.min(96, box.clientWidth * .2) ||
                    (Math.abs(dx) > 28 && Math.abs(dx) / Math.max(1, elapsed) > .42));
            const delta = direction;
            dragPage(turn ? -delta * (box.clientWidth + 12) : 0, true);
            dismissTimer = setTimeout(() => {
                reset();
                if (turn) move(delta);
            }, reduced.matches ? 0 : 180);
            return;
        }
        if (e.type === 'touchcancel' || Math.abs(drag) < Math.min(120, box.clientHeight * .18)) {
            if (drag) paint(0, true);
            return;
        }
        paint(Math.sign(drag)*box.clientHeight, true);
        box.style.opacity = '0';
        dismissTimer = setTimeout(close, reduced.matches ? 0 : 180);
    }
    box.addEventListener('touchend', finish, {passive:false});
    box.addEventListener('touchcancel', finish);
    return reset;
};
