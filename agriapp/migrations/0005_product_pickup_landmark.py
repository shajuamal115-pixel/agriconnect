from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('agriapp', '0004_communitypost'),
    ]

    operations = [
        migrations.AddField(
            model_name='product',
            name='pickup_landmark',
            field=models.CharField(
                blank=True,
                default='',
                help_text='Optional nearby landmark to help buyers find the pickup point.',
                max_length=200,
            ),
        ),
    ]
