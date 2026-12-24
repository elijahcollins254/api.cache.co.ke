# services/serializers.py
from rest_framework import serializers
from .models import Service, ServiceCategory
from marketplace.models import Shop
from marketplace.serializers import ShopSerializer, marketplace_asset_url
from uploads.models import UploadedAsset


class ServiceCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ServiceCategory
        fields = ["id", "name", "slug"]


class ServiceSerializer(serializers.ModelSerializer):
    category = serializers.CharField(source='category.slug', read_only=True, allow_null=True)
    shop = ShopSerializer(read_only=True)
    shop_id = serializers.PrimaryKeyRelatedField(
        source='shop', queryset=Shop.objects.all(), write_only=True, required=False
    )
    image_upload_id = serializers.PrimaryKeyRelatedField(
        source='image_asset',
        queryset=UploadedAsset.objects.filter(status=UploadedAsset.Status.UPLOADED, purpose='product_image'),
        write_only=True,
        required=False,
        allow_null=True,
    )

    def validate_image_upload_id(self, asset):
        if asset and asset.owner_id != self.context['request'].user.pk:
            raise serializers.ValidationError('You can only use an image you uploaded.')
        return asset

    def to_representation(self, instance):
        """Prefer a remote image URL and retain compatibility with uploaded images."""
        representation = super().to_representation(instance)
        if instance.image_asset:
            representation['image_url'] = marketplace_asset_url(
                instance.image_asset,
                self.context.get('request'),
            )
        elif not representation.get('image_url') and instance.image:
            request = self.context.get('request')
            if request:
                representation['image_url'] = request.build_absolute_uri(instance.image.url)
            else:
                representation['image_url'] = instance.image.url
        return representation

    class Meta:
        model = Service
        fields = ["id", "name", "category", "shop", "shop_id", "price", "description", "image", "image_url", "image_upload_id"]
        read_only_fields = ["id"]
