"""Only active stories returned to the signed-in Telegram account."""
import os
import threading
import time

from flask import Response, jsonify, request, session
from itsdangerous import BadData, URLSafeTimedSerializer

from data import telegram_bridge as bridge

_author_request_slot = threading.BoundedSemaphore(1)


async def _feed(client, state, hidden):
    from telethon import utils
    from telethon.tl import functions, types

    result = await client(functions.stories.GetAllStoriesRequest(
        state=state or None, next=bool(state), hidden=hidden))
    if isinstance(result, types.stories.AllStoriesNotModified):
        return dict(groups=[], next=None)
    entities = {utils.get_peer_id(x): x for x in result.users + result.chats}
    groups = []
    for group in result.peer_stories:
        peer = utils.get_peer_id(group.peer)
        person = entities.get(peer)
        if not person or getattr(person, 'deleted', False):
            continue
        # Telegram may omit the media of older stories in the initial response.
        skipped = [s.id for s in group.stories if isinstance(s, types.StoryItemSkipped)
                   and s.expire_date and s.expire_date.timestamp() > time.time()]
        stories = list(group.stories)
        if skipped:
            from telethon.errors import RPCError
            try:
                details = await client(functions.stories.GetStoriesByIDRequest(
                    peer=utils.get_input_peer(person), id=skipped))
                stories.extend(details.stories)
            except (ValueError, TypeError, RPCError):
                # Private or deleted stories should not hide other authors.
                pass
        items = []
        for story in stories:
            if not isinstance(story, types.StoryItem) or story.expire_date.timestamp() <= time.time():
                continue
            media = story.media
            if not (getattr(media, 'photo', None) or getattr(media, 'document', None)):
                continue
            forward = story.fwd_from
            source = getattr(forward, 'from_name', None)
            if getattr(forward, 'from_', None):
                original = entities.get(utils.get_peer_id(forward.from_))
                if original:
                    source = utils.get_display_name(original)
            share = None
            if person.username and story.public and not story.noforwards:
                share = f'https://t.me/{person.username}/s/{story.id}'
            items.append(dict(id=story.id, caption=story.caption or '', source=source,
                              date=int(story.date.timestamp()), expires=int(story.expire_date.timestamp()),
                              preview=bridge._story_preview(media), share=share,
                              kind='video' if getattr(media, 'document', None) else 'image',
                              views=getattr(story.views, 'views_count', None),
                              reactions=getattr(story.views, 'reactions_count', None),
                              reaction=getattr(story.sent_reaction, 'emoticon', None)))
        if items:
            groups.append(dict(peer=peer, name=utils.get_display_name(person), photo=bool(person.photo),
                               read=group.max_read_id or 0, items=sorted(items, key=lambda x: x['id'])))
    return dict(groups=groups, next=result.state if result.has_more else None)


async def _authors(client, hidden):
    """Return only three active story authors, without resolving story media."""
    from telethon import utils
    from telethon.tl import functions, types

    result = await client(functions.stories.GetAllStoriesRequest(
        state=None, next=False, hidden=hidden))
    if isinstance(result, types.stories.AllStoriesNotModified):
        return []
    entities = {utils.get_peer_id(x): x for x in result.users + result.chats}
    now = time.time()
    authors = []
    for group in result.peer_stories:
        peer = utils.get_peer_id(group.peer)
        person = entities.get(peer)
        if not person or getattr(person, 'deleted', False):
            continue
        max_read_id = group.max_read_id or 0
        active = [story for story in group.stories
                  if isinstance(story, (types.StoryItem, types.StoryItemSkipped))
                  and story.expire_date and story.expire_date.timestamp() > now]
        if not active:
            continue
        unread = sum(story.id > max_read_id for story in active)
        authors.append(dict(peer=peer, name=utils.get_display_name(person) or 'Telegram',
                            avatar=None, read=len(active) - unread, unread=unread))
        if len(authors) >= 3:
            break
    return authors


def _cached_author_avatars(owner, peers):
    """Map peers to already saved contact photos; never download an avatar."""
    if not peers:
        return {}
    from data import db_sessions
    from data.contacts import Contact, MessengerHandle

    db = db_sessions.create_session()
    try:
        rows = (db.query(MessengerHandle.tg_chat_id, Contact.id, Contact.avatar_path)
                .join(Contact, Contact.id == MessengerHandle.contact_id)
                .filter(MessengerHandle.user_id == owner,
                        MessengerHandle.messenger_name == 'Telegram',
                        MessengerHandle.tg_chat_id.in_(peers),
                        Contact.user_id == owner,
                        Contact.avatar_path.isnot(None))
                .order_by(Contact.id).all())
        result = {}
        for peer, contact_id, path in rows:
            if peer in result or not path or os.path.isabs(path):
                continue
            full = bridge._safe_media_file_path(path)
            if full and os.path.isfile(full):
                result[peer] = f'/contacts/{contact_id}/photo'
        return result
    finally:
        db.close()


async def _request(owner, action, *, state='', hidden=False, peer=None, story=None, heart=False):
    from telethon.tl import functions, types

    client = await bridge._get_client(owner)
    if not await client.is_user_authorized():
        raise RuntimeError('disconnected')
    if action == 'feed':
        return await _feed(client, state, hidden)
    if action == 'authors':
        return await _authors(client, hidden)
    target = await client.get_input_entity(peer)
    if action == 'avatar':
        return await client.download_profile_photo(target, file=bytes, download_big=False), 'image/jpeg'
    if action == 'read':
        await client(functions.stories.ReadStoriesRequest(peer=target, max_id=story))
        await client(functions.stories.IncrementStoryViewsRequest(peer=target, id=[story]))
        return dict(ok=True)
    if action == 'heart':
        reaction = types.ReactionEmoji('❤') if heart else types.ReactionEmpty()
        await client(functions.stories.SendReactionRequest(peer=target, story_id=story, reaction=reaction))
        return dict(ok=True)
    result = await client(functions.stories.GetStoriesByIDRequest(peer=target, id=[story]))
    for item in result.stories:
        if not isinstance(item, types.StoryItem) or item.id != story or item.expire_date.timestamp() <= time.time():
            continue
        doc = getattr(item.media, 'document', None)
        if doc and (doc.size > bridge._media_max_bytes() or doc.mime_type != 'video/mp4'):
            continue
        if doc or getattr(item.media, 'photo', None):
            return await client.download_media(item.media, file=bytes), 'video/mp4' if doc else 'image/jpeg'
    return None


def _call(owner, action, **args):
    return bridge._call(_request(owner, action, **args),
                        timeout=8 if action == 'authors' else 45)


def register(app):
    tokens = URLSafeTimedSerializer(app.secret_key, salt='telegram-active-story')
    private = {'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'}

    @app.get('/telegram/stories/authors.json')
    def live_story_authors():
        owner = session.get('user_id')
        if not owner:
            return '', 401
        if not bridge.connected_session(owner):
            return '', 409
        if not _author_request_slot.acquire(blocking=False):
            return '', 429, {**private, 'Retry-After': '4'}
        try:
            authors = _call(owner, 'authors', hidden=request.args.get('hidden') == '1')
            try:
                avatars = _cached_author_avatars(owner, [row['peer'] for row in authors])
            except Exception:
                # The rail works even if the local photo cache is unavailable.
                app.logger.warning('Could not inspect cached story avatars')
                avatars = {}
            for row in authors:
                row['avatar'] = avatars.get(row['peer'])
            return jsonify(groups=authors), 200, private
        except Exception:
            app.logger.exception('Could not load active story authors')
            return '', 502
        finally:
            _author_request_slot.release()

    @app.get('/telegram/stories.json')
    def live_stories():
        owner = session.get('user_id')
        if not owner:
            return '', 401
        if not bridge.connected_session(owner):
            return '', 409
        state = request.args.get('state', '')
        if len(state) > 1024:
            return '', 400
        try:
            feed = _call(owner, 'feed', state=state, hidden=request.args.get('hidden') == '1')
            for group in feed['groups']:
                def endpoint(item):
                    return '/telegram/stories/' + tokens.dumps([owner, group['peer'], item])
                group['avatar'] = endpoint(0) if group.pop('photo') else None
                for item in group['items']:
                    item['url'] = endpoint(item['id'])
            return jsonify(feed), 200, private
        except Exception:
            app.logger.exception('Could not load active stories')
            return '', 502

    @app.route('/telegram/stories/<token>', methods=['GET', 'POST'])
    def live_story(token):
        owner = session.get('user_id')
        if not owner:
            return '', 401
        try:
            account, peer, story = tokens.loads(token, max_age=3600)
        except (BadData, ValueError, TypeError):
            return '', 404
        if account != owner or not bridge.connected_session(owner):
            return '', 404
        if request.method == 'POST':
            if not story or request.headers.get('X-Requested-With') != 'XMLHttpRequest':
                return '', 403
            action = request.form.get('action')
            if action not in ('read', 'heart') or (action == 'heart' and request.form.get('on') not in ('0','1')):
                return '', 400
            try:
                return jsonify(_call(owner, action, peer=peer, story=story, heart=request.form.get('on') == '1'))
            except Exception:
                return '', 502
        try:
            result = _call(owner, 'media' if story else 'avatar', peer=peer, story=story)
        except Exception:
            return '', 502
        if not result or not result[0]:
            return '', 404
        data, mime = result
        response = Response(data, mimetype=mime, headers=private)
        return response.make_conditional(request, accept_ranges=True, complete_length=len(data))
