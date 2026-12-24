import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('marketplace', '0007_merchant_paybill_account_and_uploaded_images'),
        ('services', '0012_servicecategory_featured_on_homepage'),
        ('uploads', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='service',
            name='image_asset',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='merchant_service_images',
                to='uploads.uploadedasset',
            ),
        ),
    ]
