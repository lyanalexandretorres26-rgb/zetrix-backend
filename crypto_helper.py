"""
crypto_helper.py
=================
Criptografia simétrica (Fernet) dos dados de login e senha das contas de jogos.

Regra de segurança do projeto:
- O login/senha de cada conta SÓ existe em texto plano em memória, nunca em disco.
- No banco, ficam sempre como token Fernet (string) em colunas VARCHAR(512).
- A descriptografia só acontece no momento de entregar os dados ao comprador,
  após a confirmação do pagamento (status == approved no Mercado Pago).
"""

from cryptography.fernet import Fernet, InvalidToken
from config import Config

_fernet = Fernet(Config.FERNET_KEY.encode() if isinstance(Config.FERNET_KEY, str) else Config.FERNET_KEY)


def encrypt_data(plain_text: str) -> str:
    """Criptografa uma string (login ou senha) e retorna o token Fernet como str."""
    if plain_text is None:
        return None
    token = _fernet.encrypt(plain_text.encode("utf-8"))
    return token.decode("utf-8")


def decrypt_data(token_str: str) -> str:
    """Descriptografa um token Fernet salvo no banco e retorna o texto original."""
    if token_str is None:
        return None
    try:
        plain = _fernet.decrypt(token_str.encode("utf-8"))
        return plain.decode("utf-8")
    except InvalidToken:
        # Token inválido ou chave FERNET_KEY divergente da usada para criptografar
        raise ValueError("Não foi possível descriptografar os dados da conta (token inválido).")


def generate_new_key() -> str:
    """Utilitário para gerar uma nova FERNET_KEY (rode manualmente, uma vez, e guarde no .env)."""
    return Fernet.generate_key().decode("utf-8")


if __name__ == "__main__":
    # python crypto_helper.py  -> imprime uma nova chave para colocar no .env
    print(generate_new_key())
