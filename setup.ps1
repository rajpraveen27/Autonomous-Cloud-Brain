# Activate virtual environment, install requirements, run migrations, and prompt for superuser
& .\project\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python manage.py migrate
Write-Host "Now create a superuser (interactive):"
python manage.py createsuperuser
