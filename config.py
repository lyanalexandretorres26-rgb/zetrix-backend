"""
config.py
=========
Configuração central do backend VaultPlay.

Todas as credenciais sensíveis (DB, Mercado Pago, chave Fernet, secret do Flask)
são lidas de variáveis de ambiente — nunca ficam hardcoded no código-fonte.

Crie um arquivo .env na raiz do projeto (NUNCA versionar no git) com:

    DB_HOST=127.0.0.1
    DB_PORT=3306
    DB_USER=vaultplay
    DB_PASSWORD=troque_esta_senha
    DB_NAME=vaultplay

    SECRET_KEY=chave_gerada_com_secrets.token_hex(32)
    FERNET_KEY=chave_gerada_com_Fernet.generate_key()

    MP_ACCESS_TOKEN=APP_USR-...
    MP_PUBLIC_KEY=APP_USR-...
    MP_WEBHOOK_SECRET=assinatura_secreta_do_painel_mercado_pago

    CLOUDINARY_CLOUD_NAME=seu_cloud_name
    CLOUDINARY_API_KEY=sua_api_key
    CLOUDINARY_API_SECRET=sua_api_secret

    RESERVATION_MINUTES=15
    FRONTEND_ORIGIN=https://seu-site.netlify.app
    BACKEND_PUBLIC_URL=https://seu-backend.onrender.com
"""

import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    # ---- MySQL ----
    DB_HOST = os.environ.get("DB_HOST", "127.0.0.1")
    DB_PORT = int(os.environ.get("DB_PORT", 3306))
    DB_USER = os.environ.get("DB_USER", "vaultplay")
    DB_PASSWORD = os.environ.get("DB_PASSWORD", "")
    DB_NAME = os.environ.get("DB_NAME", "vaultplay")

    # ---- Flask / sessão ----
    SECRET_KEY = os.environ.get("SECRET_KEY")
    if not SECRET_KEY:
        raise RuntimeError(
            "SECRET_KEY não definido. Defina a variável de ambiente SECRET_KEY."
        )

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Site roda 100% em HTTPS (Render + Netlify), então isso fica fixo em True.
    # Se um dia precisar testar localmente em HTTP puro, mude manualmente aqui
    # (não deixe configurável por env var por engano em produção).
    SESSION_COOKIE_SECURE = True

    # ---- Criptografia dos dados de login/senha das contas ----
    FERNET_KEY = os.environ.get("FERNET_KEY")
    if not FERNET_KEY:
        raise RuntimeError(
            "FERNET_KEY não definido. Gere uma com:\n"
            "  python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\""
        )

    # ---- Mercado Pago ----
    MP_ACCESS_TOKEN = os.environ.get("MP_ACCESS_TOKEN")
    MP_PUBLIC_KEY = os.environ.get("MP_PUBLIC_KEY")
    if not MP_ACCESS_TOKEN:
        raise RuntimeError("MP_ACCESS_TOKEN não definido.")

    MP_WEBHOOK_SECRET = os.environ.get("MP_WEBHOOK_SECRET")
    if not MP_WEBHOOK_SECRET:
        raise RuntimeError("MP_WEBHOOK_SECRET não definido.")

    # ---- Cloudinary (armazenamento das imagens das contas) ----
    CLOUDINARY_CLOUD_NAME = os.environ.get("CLOUDINARY_CLOUD_NAME")
    CLOUDINARY_API_KEY = os.environ.get("CLOUDINARY_API_KEY")
    CLOUDINARY_API_SECRET = os.environ.get("CLOUDINARY_API_SECRET")
    if not (CLOUDINARY_CLOUD_NAME and CLOUDINARY_API_KEY and CLOUDINARY_API_SECRET):
        raise RuntimeError(
            "Credenciais do Cloudinary não definidas. Configure CLOUDINARY_CLOUD_NAME, "
            "CLOUDINARY_API_KEY e CLOUDINARY_API_SECRET (crie uma conta gratuita em "
            "cloudinary.com e pegue os valores no Dashboard)."
        )

    # ---- Regras de negócio ----
    RESERVATION_MINUTES = int(os.environ.get("RESERVATION_MINUTES", 15))

    # ---- CORS: origem do front-end estático ----
    FRONTEND_ORIGIN = os.environ.get("FRONTEND_ORIGIN", "https://zetrixstore.com.br/")

    # URL pública do backend, usada nas notification_url do Mercado Pago
    BACKEND_PUBLIC_URL = os.environ.get("BACKEND_PUBLIC_URL", "https://zetrix-backend.onrender.com")
