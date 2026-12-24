from django.db import migrations, models
import django.db.models.deletion


def assign_paybill_account_numbers(apps, schema_editor):
    MerchantProfile = apps.get_model('marketplace', 'MerchantProfile')
    for merchant in MerchantProfile.objects.filter(paybill_account_number__isnull=True).order_by('pk').iterator():
        MerchantProfile.objects.filter(pk=merchant.pk).update(
            paybill_account_number=str(100000 + merchant.pk),
        )


class Migration(migrations.Migration):

    dependencies = [
        ('marketplace', '0006_productcategory_featured_on_homepage'),
        ('uploads', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='merchantprofile',
            name='paybill_account_number',
            field=models.CharField(
                blank=True,
                editable=False,
                help_text='Stable numeric account reference for the Cache Industries Paybill.',
                max_length=16,
                null=True,
                unique=True,
            ),
        ),
        migrations.RunPython(assign_paybill_account_numbers, migrations.RunPython.noop),
        migrations.AddField(
            model_name='shop',
            name='logo_asset',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='merchant_shop_logos',
                to='uploads.uploadedasset',
            ),
        ),
        migrations.AddField(
            model_name='shop',
            name='banner_asset',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='merchant_shop_banners',
                to='uploads.uploadedasset',
            ),
        ),
        migrations.AddField(
            model_name='product',
            name='image_asset',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='merchant_product_images',
                to='uploads.uploadedasset',
            ),
        ),
    ]
