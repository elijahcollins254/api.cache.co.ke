import hashlib
import json
import logging
from functools import lru_cache

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from redis import Redis
from redis.exceptions import RedisError

from orders.models import IncomingCallSession


logger = logging.getLogger(__name__)
ACTIVE_CALLS_INDEX_KEY = 'cache:voice:active-call-sessions'
CONTEXT_KEY_PREFIX = 'cache:voice:call-context:'


def _session_reference(session_id):
    return hashlib.sha256(session_id.encode('utf-8')).hexdigest()


def context_cache_key(session_id):
    return CONTEXT_KEY_PREFIX + _session_reference(session_id)


def _log_redis_failure(event, error):
    logger.error(json.dumps({
        'event': event,
        'error_type': type(error).__name__,
    }, sort_keys=True))


@lru_cache(maxsize=4)
def _client_for_url(redis_url):
    return Redis.from_url(
        redis_url,
        decode_responses=True,
        socket_connect_timeout=0.25,
        socket_timeout=0.25,
    )


def get_redis_client():
    redis_url = settings.VOICE_CONTEXT_REDIS_URL
    if not redis_url:
        return None
    try:
        return _client_for_url(redis_url)
    except (RedisError, ValueError) as error:
        _log_redis_failure('active_call_redis_configuration_invalid', error)
        return None


def _remaining_ttl(session, now=None):
    now = now or timezone.now()
    return max(0, int((session.context_expires_at - now).total_seconds()))


def store_active_context(session, context):
    client = get_redis_client()
    if client is None:
        return False
    ttl = _remaining_ttl(session)
    if ttl <= 0 or session.is_active is not True:
        remove_active_context(session.sautikit_session_id)
        return False

    reference = _session_reference(session.sautikit_session_id)
    try:
        pipeline = client.pipeline(transaction=True)
        pipeline.set(
            context_cache_key(session.sautikit_session_id),
            json.dumps(context, separators=(',', ':')),
            ex=ttl,
        )
        pipeline.zadd(
            ACTIVE_CALLS_INDEX_KEY,
            {reference: session.context_expires_at.timestamp()},
        )
        pipeline.expire(ACTIVE_CALLS_INDEX_KEY, ttl)
        pipeline.execute()
    except RedisError as error:
        _log_redis_failure('active_call_context_store_failed', error)
        return False
    return True


def get_cached_context(session_id):
    client = get_redis_client()
    if client is None:
        return None
    try:
        cached = client.get(context_cache_key(session_id))
    except RedisError as error:
        _log_redis_failure('active_call_context_read_failed', error)
        return None
    if cached is None:
        return None
    try:
        context = json.loads(cached)
    except (TypeError, ValueError):
        logger.warning(json.dumps({
            'event': 'active_call_context_cache_invalid',
        }))
        return None
    return context if isinstance(context, dict) else None


def sync_active_call_index(sessions):
    client = get_redis_client()
    if client is None:
        return
    now = timezone.now()
    active_sessions = [
        session for session in sessions
        if session.is_active is True and _remaining_ttl(session, now) > 0
    ]
    active_references = {
        _session_reference(session.sautikit_session_id)
        for session in active_sessions
    }

    try:
        existing_references = set(client.zrange(ACTIVE_CALLS_INDEX_KEY, 0, -1))
        stale_references = existing_references - active_references
        pipeline = client.pipeline(transaction=True)
        for reference in stale_references:
            pipeline.zrem(ACTIVE_CALLS_INDEX_KEY, reference)
        if active_sessions:
            pipeline.zadd(
                ACTIVE_CALLS_INDEX_KEY,
                {
                    _session_reference(session.sautikit_session_id):
                        session.context_expires_at.timestamp()
                    for session in active_sessions
                },
            )
            pipeline.expire(
                ACTIVE_CALLS_INDEX_KEY,
                max(_remaining_ttl(session, now) for session in active_sessions),
            )
        else:
            pipeline.delete(ACTIVE_CALLS_INDEX_KEY)
        pipeline.execute()
    except RedisError as error:
        _log_redis_failure('active_call_index_sync_failed', error)


def _indexed_active_references(now):
    client = get_redis_client()
    if client is None:
        return None
    try:
        now_timestamp = now.timestamp()
        client.zremrangebyscore(ACTIVE_CALLS_INDEX_KEY, '-inf', now_timestamp)
        return set(client.zrangebyscore(
            ACTIVE_CALLS_INDEX_KEY,
            now_timestamp,
            '+inf',
        ))
    except RedisError as error:
        _log_redis_failure('active_call_index_read_failed', error)
        return None


def get_active_incoming_sessions():
    now = timezone.now()
    expire_stale_active_sessions(now)
    with transaction.atomic():
        sessions = list(
            IncomingCallSession.objects.filter(
                direction='inbound',
                is_active=True,
                context_expires_at__gt=now,
            ).select_related('customer').prefetch_related(
                'orders__service',
                'orders__services',
            ).order_by('created_at')
        )
    indexed_references = _indexed_active_references(now)
    expected_references = {
        _session_reference(session.sautikit_session_id)
        for session in sessions
    }
    if indexed_references is None or indexed_references != expected_references:
        sync_active_call_index(sessions)
    return sessions


def remove_active_context(session_id):
    client = get_redis_client()
    if client is None:
        return
    try:
        pipeline = client.pipeline(transaction=True)
        pipeline.delete(context_cache_key(session_id))
        pipeline.zrem(
            ACTIVE_CALLS_INDEX_KEY,
            _session_reference(session_id),
        )
        pipeline.execute()
    except RedisError as error:
        _log_redis_failure('active_call_context_remove_failed', error)


def expire_stale_active_sessions(now=None):
    now = now or timezone.now()
    expired_sessions = list(
        IncomingCallSession.objects.filter(
            direction='inbound',
            is_active=True,
            context_expires_at__lte=now,
        ).only('pk', 'sautikit_session_id')
    )
    if not expired_sessions:
        return 0

    IncomingCallSession.objects.filter(
        pk__in=[session.pk for session in expired_sessions]
    ).update(
        is_active=False,
        call_status='expired',
        updated_at=now,
    )
    for session in expired_sessions:
        remove_active_context(session.sautikit_session_id)
    return len(expired_sessions)
