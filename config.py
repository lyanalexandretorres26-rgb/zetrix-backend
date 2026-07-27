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

    SECRET_KEY=xand2606@
    FERNET_KEY=chave_gerada_com_Fernet.generate_key()

    MP_ACCESS_TOKEN=TEST-xxxxxxxx-xxxxxx   # TEST-5963347097577315-072414-1f42c9ae2c51fecccc0395e67e679d1d-60114903
    MP_PUBLIC_KEY=TEST-xxxxxxxx-xxxxxx     #TEST-4428ad61-adf6-4bc3-861b-883837143132

    RESERVATION_MINUTES=15
    FRONTEND_ORIGIN=http://127.0.0.1:5500  # origem do front-end estático, para CORS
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
    # Em produção com HTTPS, defina SESSION_COOKIE_SECURE=True via variável de ambiente
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"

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

    # ---- Regras de negócio ----
    RESERVATION_MINUTES = int(os.environ.get("RESERVATION_MINUTES", 15))

    # ---- CORS: origem do front-end estático ----
    FRONTEND_ORIGIN = os.environ.get("FRONTEND_ORIGIN", "http://127.0.0.1:5500")

    # URL pública do backend, usada nas notification_url do Mercado Pago
    BACKEND_PUBLIC_URL = os.environ.get("BACKEND_PUBLIC_URL", "http://127.0.0.1:5000")
