from pathlib import PurePosixPath

IMAGE_TYPES = {
    'image/jpeg': {'.jpg', '.jpeg'},
    'image/png': {'.png'},
    'image/webp': {'.webp'},
}

AUDIO_TYPES = {
    'audio/mpeg': {'.mp3', '.mpga'},
    'audio/wav': {'.wav'},
    'audio/x-wav': {'.wav'},
    'audio/mp4': {'.m4a', '.mp4'},
    'audio/flac': {'.flac'},
    'audio/ogg': {'.ogg', '.oga'},
}

UPLOAD_POLICIES = {
    'profile_image': {
        'max_bytes': 5 * 1024 * 1024,
        'content_types': IMAGE_TYPES,
    },
    'shop_logo': {
        'max_bytes': 5 * 1024 * 1024,
        'content_types': IMAGE_TYPES,
    },
    'shop_banner': {
        'max_bytes': 10 * 1024 * 1024,
        'content_types': IMAGE_TYPES,
    },
    'product_image': {
        'max_bytes': 10 * 1024 * 1024,
        'content_types': IMAGE_TYPES,
    },
    'audio_distribution': {
        'max_bytes': 250 * 1024 * 1024,
        'content_types': AUDIO_TYPES,
    },
    'document': {
        'max_bytes': 20 * 1024 * 1024,
        'content_types': {'application/pdf': {'.pdf'}},
    },
}


def filename_extension(filename):
    return PurePosixPath(filename.replace('\\', '/')).suffix.lower()
