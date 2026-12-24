from rest_framework import serializers

from .models import UploadedAsset
from .policies import UPLOAD_POLICIES, filename_extension


class PresignUploadSerializer(serializers.Serializer):
    purpose = serializers.ChoiceField(choices=tuple(UPLOAD_POLICIES))
    filename = serializers.CharField(max_length=255, trim_whitespace=True)
    content_type = serializers.CharField(max_length=127, trim_whitespace=True)
    size_bytes = serializers.IntegerField(min_value=1)

    def validate_filename(self, value):
        normalized = value.replace('\\', '/').rsplit('/', 1)[-1].strip()
        if not normalized or normalized in {'.', '..'}:
            raise serializers.ValidationError('A valid filename is required.')
        return normalized

    def validate(self, attrs):
        policy = UPLOAD_POLICIES[attrs['purpose']]
        content_type = attrs['content_type'].lower()
        extension = filename_extension(attrs['filename'])
        allowed_extensions = policy['content_types'].get(content_type)
        if not allowed_extensions or extension not in allowed_extensions:
            raise serializers.ValidationError({
                'content_type': 'This file type is not allowed for the selected upload purpose.',
            })
        if attrs['size_bytes'] > policy['max_bytes']:
            raise serializers.ValidationError({
                'size_bytes': f"This file exceeds the {policy['max_bytes']} byte limit for this upload purpose.",
            })
        attrs['content_type'] = content_type
        return attrs


class UploadedAssetSerializer(serializers.ModelSerializer):
    class Meta:
        model = UploadedAsset
        fields = [
            'id',
            'purpose',
            'original_filename',
            'object_key',
            'content_type',
            'size_bytes',
            'status',
            'created_at',
            'uploaded_at',
        ]
        read_only_fields = fields
