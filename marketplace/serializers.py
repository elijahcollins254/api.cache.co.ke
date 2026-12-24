from django.utils.text import slugify
from rest_framework import serializers

from .models import MerchantProfile, Shop, ShopCategory, Product, ProductCategory
from uploads.models import UploadedAsset


def marketplace_asset_url(asset, request):
    if not asset or not request:
        return None
    return request.build_absolute_uri(f'/uploads/{asset.pk}/marketplace-image/')


class MerchantProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = MerchantProfile
        fields = [
            'id',
            'merchant_username',
            'business_name',
            'phone',
            'email',
            'description',
            'status',
            'is_verified',
            'paybill_account_number',
            'created_at',
        ]
        read_only_fields = ['id', 'status', 'is_verified', 'paybill_account_number', 'created_at']

class ShopCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ShopCategory
        fields = ['id', 'name', 'slug', 'description']


class ProductCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = ProductCategory
        fields = ['id', 'name', 'slug', 'description']


class ShopSerializer(serializers.ModelSerializer):
    owner = MerchantProfileSerializer(read_only=True, allow_null=True)
    merchant_username = serializers.SerializerMethodField()
    catalog_count = serializers.IntegerField(read_only=True, required=False)
    category = ShopCategorySerializer(read_only=True, allow_null=True)
    category_id = serializers.PrimaryKeyRelatedField(
        source='category',
        queryset=ShopCategory.objects.filter(is_active=True),
        write_only=True,
        required=False,
        allow_null=True,
    )
    logo_upload_id = serializers.PrimaryKeyRelatedField(
        source='logo_asset',
        queryset=UploadedAsset.objects.filter(status=UploadedAsset.Status.UPLOADED, purpose='shop_logo'),
        write_only=True,
        required=False,
        allow_null=True,
    )
    banner_upload_id = serializers.PrimaryKeyRelatedField(
        source='banner_asset',
        queryset=UploadedAsset.objects.filter(status=UploadedAsset.Status.UPLOADED, purpose='shop_banner'),
        write_only=True,
        required=False,
        allow_null=True,
    )
    logo_url = serializers.SerializerMethodField()
    banner_url = serializers.SerializerMethodField()

    class Meta:
        model = Shop
        fields = [
            'id',
            'owner',
            'merchant_username',
            'catalog_count',
            'category',
            'category_id',
            'name',
            'slug',
            'description',
            'logo',
            'banner',
            'logo_upload_id',
            'banner_upload_id',
            'logo_url',
            'banner_url',
            'is_verified',
            'status',
            'created_at',
        ]
        read_only_fields = ['id', 'owner', 'merchant_username', 'created_at']

    def get_merchant_username(self, obj):
        return obj.owner.merchant_username if obj.owner else None

    def validate_logo_upload_id(self, asset):
        if asset and asset.owner_id != self.context['request'].user.pk:
            raise serializers.ValidationError('You can only use an image you uploaded.')
        return asset

    def validate_banner_upload_id(self, asset):
        if asset and asset.owner_id != self.context['request'].user.pk:
            raise serializers.ValidationError('You can only use an image you uploaded.')
        return asset

    def get_logo_url(self, obj):
        request = self.context.get('request')
        return marketplace_asset_url(obj.logo_asset, request) or (
            request.build_absolute_uri(obj.logo.url) if request and obj.logo else None
        )

    def get_banner_url(self, obj):
        request = self.context.get('request')
        return marketplace_asset_url(obj.banner_asset, request) or (
            request.build_absolute_uri(obj.banner.url) if request and obj.banner else None
        )


class ProductSerializer(serializers.ModelSerializer):
    shop = ShopSerializer(read_only=True)
    category = ProductCategorySerializer(read_only=True, allow_null=True)
    category_id = serializers.PrimaryKeyRelatedField(
        source='category',
        queryset=ProductCategory.objects.filter(is_active=True),
        write_only=True,
        required=False,
        allow_null=True,
    )
    shop_id = serializers.PrimaryKeyRelatedField(
        source='shop',
        queryset=Shop.objects.all(),
        write_only=True,
    )
    slug = serializers.SlugField(required=False, allow_blank=True)
    image_upload_id = serializers.PrimaryKeyRelatedField(
        source='image_asset',
        queryset=UploadedAsset.objects.filter(status=UploadedAsset.Status.UPLOADED, purpose='product_image'),
        write_only=True,
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Product
        fields = [
            'id',
            'shop',
            'shop_id',
            'category',
            'category_id',
            'name',
            'slug',
            'description',
            'price',
            'stock_quantity',
            'image',
            'image_url',
            'image_upload_id',
            'is_active',
            'created_at',
        ]
        read_only_fields = ['id', 'created_at', 'shop']

    def validate(self, attrs):
        attrs = dict(attrs)
        attrs['slug'] = attrs.get('slug') or slugify(attrs.get('name', ''))
        if not attrs['slug']:
            raise serializers.ValidationError({'slug': 'A valid product slug is required.'})
        return attrs

    def validate_image_upload_id(self, asset):
        if asset and asset.owner_id != self.context['request'].user.pk:
            raise serializers.ValidationError('You can only use an image you uploaded.')
        return asset

    def to_representation(self, instance):
        representation = super().to_representation(instance)
        if instance.image_asset:
            representation['image_url'] = marketplace_asset_url(
                instance.image_asset,
                self.context.get('request'),
            )
        elif not representation.get('image_url') and instance.image:
            request = self.context.get('request')
            representation['image_url'] = (
                request.build_absolute_uri(instance.image.url) if request else instance.image.url
            )
        return representation
