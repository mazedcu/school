# School Management System - Deployment Guide

## Prerequisites

- Python 3.14+
- uv (Python package manager)
- PostgreSQL (recommended for production)

## Local Development Setup

1. **Install dependencies:**

   ```bash
   uv sync
   ```

2. **Set up environment variables:**
   - Copy `.env` and update values for your environment
   - For development, set `DEBUG=True`, `ALLOWED_HOSTS=localhost,127.0.0.1`

3. **Run migrations:**

   ```bash
   uv run python manage.py migrate
   ```

4. **Collect static files:**

   ```bash
   uv run python manage.py collectstatic --noinput
   ```

5. **Run development server:**
   ```bash
   uv run python manage.py runserver
   ```

## Production Deployment

### 1. Environment Setup

- Set `DEBUG=False` in `.env`
- Add your domain to `ALLOWED_HOSTS`
- Generate a secure `SECRET_KEY`
- Configure database (PostgreSQL recommended)

### 2. Database Migration (PostgreSQL)

Update `settings.py` DATABASES section:

```python
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': config('DB_NAME'),
        'USER': config('DB_USER'),
        'PASSWORD': config('DB_PASSWORD'),
        'HOST': config('DB_HOST', default='localhost'),
        'PORT': config('DB_PORT', default='5432'),
    }
}
```

### 3. Email Configuration

Update `.env` with SMTP settings:

```
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.your-provider.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=your-email@domain.com
EMAIL_HOST_PASSWORD=your-password
```

### 4. Web Server Setup (Gunicorn + Nginx)

**Install Gunicorn:**

```bash
uv run pip install gunicorn
```

**Run with Gunicorn:**

```bash
uv run gunicorn sms_project.wsgi:application --bind 0.0.0.0:8000
```

**Nginx Configuration** (example):

```nginx
server {
    listen 80;
    server_name yourdomain.com;

    location = /favicon.ico { access_log off; log_not_found off; }
    location /static/ {
        alias /path/to/your/project/staticfiles/;
    }

    location / {
        include proxy_params;
        proxy_pass http://127.0.0.1:8000;
    }
}
```

### 5. SSL Certificate (Let's Encrypt)

```bash
sudo certbot --nginx -d yourdomain.com
```

### 6. Process Management (systemd)

Create `/etc/systemd/system/school-management.service`:

```ini
[Unit]
Description=School Management Django App
After=network.target

[Service]
User=your-user
Group=your-group
WorkingDirectory=/path/to/your/project
Environment="PATH=/path/to/your/project/.venv/bin"
ExecStart=/path/to/your/project/.venv/bin/gunicorn sms_project.wsgi:application --bind 0.0.0.0:8000
Restart=always

[Install]
WantedBy=multi-user.target
```

**Enable and start:**

```bash
sudo systemctl enable school-management
sudo systemctl start school-management
```

## Security Checklist

- [ ] DEBUG = False
- [ ] SECRET_KEY is secure and unique
- [ ] ALLOWED_HOSTS configured
- [ ] SSL/HTTPS enabled
- [ ] Database credentials secured
- [ ] Regular backups configured
- [ ] Firewall configured
- [ ] Updates applied regularly

## Monitoring

- Set up logging
- Monitor server resources
- Configure error tracking (Sentry recommended)
- Set up automated backups
