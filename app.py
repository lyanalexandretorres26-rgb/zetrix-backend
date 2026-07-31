"""
app.py
======
Backend Flask do VaultPlay. Integra-se ao front-end estático (index.html)
já existente, expondo uma API REST em http://127.0.0.1:5000.

Rotas principais:
  Autenticação:
    POST /api/auth/register
    POST /api/auth/login
    POST /api/auth/logout
    GET  /api/auth/me

  Catálogo (substitui o array ACCOUNTS mockado do front-end):
    GET  /api/accounts
    GET  /api/accounts/<id>

  Compra:
    POST /api/cart/reserve            -> reserva 1 conta (trava a linha, expira em N min)
    POST /api/checkout/pix            -> cria pagamento PIX (Mercado Pago)
    POST /api/checkout/card           -> cria pagamento com cartão (token do SDK v2)
    POST /api/webhook/mercadopago     -> notificação do Mercado Pago (confirma venda)
    GET  /api/orders/<codigo>/status  -> polling de status do pedido pelo front-end
    GET  /api/orders/<codigo>/credentials -> entrega login/senha (só após aprovado)

  Vender conta:
    POST /api/sell

  Painel administrativo (is_admin=1):
    GET    /api/admin/accounts
    POST   /api/admin/accounts
    PUT    /api/admin/accounts/<id>
    DELETE /api/admin/accounts/<id>
    POST   /api/admin/upload-image
    GET    /api/admin/orders
    GET    /api/admin/sell-requests
    POST   /api/admin/sell-requests/<id>/approve
"""
import os
import random
import uuid
from functools import wraps
from datetime import datetime, timedelta, timezone

from flask import Flask, request, jsonify, session, render_template
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from werkzeug.security import check_password_hash, generate_password_hash
import mercadopago
import cloudinary
import cloudinary.uploader

from config import Config
import db_helper as db
from crypto_helper import encrypt_data, decrypt_data
from webhook_helper import validar_assinatura_webhook

cloudinary.config(
    cloud_name=Config.CLOUDINARY_CLOUD_NAME,
    api_key=Config.CLOUDINARY_API_KEY,
    api_secret=Config.CLOUDINARY_API_SECRET,
    secure=True,
)

app = Flask(__name__)

limiter = Limiter(get_remote_address, app=app, default_limits=[])

app.secret_key = Config.SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=Config.SESSION_COOKIE_HTTPONLY,
    SESSION_COOKIE_SAMESITE=Config.SESSION_COOKIE_SAMESITE,
    SESSION_COOKIE_SECURE=Config.SESSION_COOKIE_SECURE,
)

# supports_credentials=True porque usamos cookie de sessão do Flask
CORS(app, supports_credentials=True, origins=[Config.FRONTEND_ORIGIN])


@app.after_request
def adicionar_headers_seguranca(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


sdk = mercadopago.SDK(Config.MP_ACCESS_TOKEN)


@app.route("/")
def home():
    return render_template("index.html")


# ============================================================
# Helpers / decorators
# ============================================================
def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "usuario_id" not in session:
            return jsonify({"erro": "Faça login para continuar."}), 401
        return fn(*args, **kwargs)
    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "usuario_id" not in session or not session.get("is_admin"):
            return jsonify({"erro": "Acesso restrito ao administrador."}), 403
        return fn(*args, **kwargs)
    return wrapper


def gerar_codigo_pedido():
    return "VP-" + str(random.randint(100000, 999999))


def conta_to_json(row):
    """Converte uma linha de `contas` no mesmo formato do antigo array ACCOUNTS do front-end."""
    return {
        "id": row["id"],
        "game": row["jogo"],
        "title": row["titulo"],
        "price": float(row["preco"]),
        "rank": row["rank_nivel"],
        "level": row["nivel"],
        "skins": row["qtd_skins"],
        "verified": bool(row["verificada"]),
        "tier": row["tier"],
        "desc": row["descricao"],
        "imagem": row.get("imagem"),
        "status": row.get("status", "DISPONIVEL"),
    }


# ============================================================
# AUTENTICAÇÃO
# ============================================================
@limiter.limit("3 per hour")
@app.post("/api/auth/register")
def register():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"erro": "Content-Type deve ser application/json."}), 415
    nome = (data.get("nome") or "").strip()
    email = (data.get("email") or "").strip().lower()
    senha = data.get("senha") or ""

    if not nome or not email or len(senha) < 6:
        return jsonify({"erro": "Nome, e-mail e senha (mín. 6 caracteres) são obrigatórios."}), 400

    conn = db.get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id FROM usuarios WHERE email = %s", (email,))
        if cur.fetchone():
            return jsonify({"erro": "Já existe uma conta com esse e-mail."}), 409

        senha_hash = generate_password_hash(senha)
        cur.execute(
            "INSERT INTO usuarios (nome, email, senha_hash) VALUES (%s, %s, %s)",
            (nome, email, senha_hash),
        )
        conn.commit()
        usuario_id = cur.lastrowid
    finally:
        conn.close()

    session["usuario_id"] = usuario_id
    session["is_admin"] = False
    return jsonify({"id": usuario_id, "nome": nome, "email": email})


@limiter.limit("5 per minute")
@app.post("/api/auth/login")
def login():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"erro": "Content-Type deve ser application/json."}), 415
    email = (data.get("email") or "").strip().lower()
    senha = data.get("senha") or ""

    conn = db.get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT * FROM usuarios WHERE email = %s", (email,))
        usuario = cur.fetchone()
    finally:
        conn.close()

    if not usuario or not check_password_hash(usuario["senha_hash"], senha):
        return jsonify({"erro": "E-mail ou senha inválidos."}), 401

    session["usuario_id"] = usuario["id"]
    session["is_admin"] = bool(usuario["is_admin"])
    return jsonify({"id": usuario["id"], "nome": usuario["nome"], "email": usuario["email"]})


@app.post("/api/auth/logout")
def logout():
    session.clear()
    return jsonify({"ok": True})


@app.get("/api/auth/me")
def me():
    if "usuario_id" not in session:
        return jsonify({"autenticado": False})
    return jsonify({
        "autenticado": True,
        "id": session["usuario_id"],
        "is_admin": session.get("is_admin", False),
    })


# ============================================================
# CATÁLOGO
# ============================================================
@app.get("/api/categories")
def listar_categorias():
    """
    Lista os jogos/categorias cadastrados no banco. Usada pelo Painel Admin
    pra preencher o seletor de jogo com os jogos que realmente existem no
    site — em vez de deixar o admin digitar livremente e arriscar criar
    categorias duplicadas/digitadas errado (ex: "valorant" vs "Valorant").
    """
    conn = db.get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id, nome, icone FROM categorias ORDER BY nome ASC")
        rows = cur.fetchall()
    finally:
        conn.close()
    return jsonify(rows)


@app.get("/api/accounts")
def listar_contas():
    game = request.args.get("game")
    tiers = request.args.getlist("tier")  # ?tier=comum&tier=raro...
    min_price = request.args.get("min", type=float)
    max_price = request.args.get("max", type=float)
    only_verified = request.args.get("verified") == "1"
    search = request.args.get("q")
    sort = request.args.get("sort", "relevance")

    rows = db.listar_contas_disponiveis(
        categoria_nome=game,
        tiers=tiers or None,
        preco_min=min_price,
        preco_max=max_price,
        apenas_verificadas=only_verified,
        busca=search,
        ordenacao=sort,
    )
    return jsonify([conta_to_json(r) for r in rows])


@app.get("/api/accounts/<int:conta_id>")
def detalhe_conta(conta_id):
    row = db.buscar_conta_publica(conta_id)
    if not row or row["status"] != "DISPONIVEL":
        return jsonify({"erro": "Conta não encontrada ou indisponível."}), 404
    return jsonify(conta_to_json(row))


# ============================================================
# RESERVA (evita venda dupla enquanto o comprador finaliza o pagamento)
# ============================================================
@app.post("/api/cart/reserve")
@login_required
def reservar():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"erro": "Content-Type deve ser application/json."}), 415
    conta_id = data.get("conta_id")
    try:
        expira_em = db.reservar_conta(conta_id, session["usuario_id"])
    except db.ContaIndisponivelError as e:
        return jsonify({"erro": str(e)}), 409

    return jsonify({"reservado": True, "expira_em": expira_em.isoformat()})


# ============================================================
# CHECKOUT — MERCADO PAGO
# ============================================================
@app.post("/api/checkout/pix")
@login_required
def checkout_pix():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"erro": "Content-Type deve ser application/json."}), 415
    conta_id = data.get("conta_id")
    email = data.get("email")

    conta = db.buscar_conta_publica(conta_id)
    if not conta or conta["status"] != "RESERVADO" or conta["reservado_por"] != session["usuario_id"]:
        return jsonify({"erro": "Reserve a conta antes de pagar."}), 409

    codigo_pedido = gerar_codigo_pedido()
    pedido_id = db.criar_pedido(
        session["usuario_id"], conta_id, conta["preco"], "pix", codigo_pedido
    )

    expira_em = datetime.now(timezone.utc) + timedelta(minutes=Config.RESERVATION_MINUTES)

    payment_data = {
        "transaction_amount": float(conta["preco"]),
        "description": f"VaultPlay - {conta['titulo']}",
        "payment_method_id": "pix",
        "payer": {"email": email},
        "notification_url": f"{Config.BACKEND_PUBLIC_URL}/api/webhook/mercadopago",
        "external_reference": codigo_pedido,
        "date_of_expiration": expira_em.strftime("%Y-%m-%dT%H:%M:%S.000+00:00"),
    }
    request_options = mercadopago.config.RequestOptions()
    request_options.custom_headers = {"x-idempotency-key": str(uuid.uuid4())}

    try:
        result = sdk.payment().create(payment_data, request_options)
        payment = result["response"]
        if result["status"] not in (200, 201):
            raise RuntimeError(payment.get("message", "Erro desconhecido do Mercado Pago."))
    except Exception as e:
        app.logger.error(f"Falha ao criar pagamento PIX (pedido {codigo_pedido}): {e}")
        db.atualizar_status_pedido(pedido_id, "CANCELADO")
        db.liberar_reserva(conta_id)
        return jsonify({"erro": "Não foi possível gerar o PIX no momento. Tente novamente em instantes."}), 502

    db.atualizar_status_pedido(pedido_id, "PENDENTE", mp_payment_id=payment.get("id"))

    poi = payment.get("point_of_interaction", {}).get("transaction_data", {})
    return jsonify({
        "codigo_pedido": codigo_pedido,
        "qr_code": poi.get("qr_code"),
        "qr_code_base64": poi.get("qr_code_base64"),
        "mp_payment_id": payment.get("id"),
        "status": payment.get("status"),
    })


@app.post("/api/checkout/card")
@login_required
def checkout_card():
    """
    Espera um `card_token` já gerado no front-end pelo SDK v2 do Mercado
    Pago (nunca o número do cartão em si).
    """
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"erro": "Content-Type deve ser application/json."}), 415
    conta_id = data.get("conta_id")
    card_token = data.get("card_token")
    installments = data.get("installments", 1)
    email = data.get("email")
    payment_method_id = data.get("payment_method_id")  # ex: "visa", "master"
    identification_type = data.get("identification_type")
    identification_number = data.get("identification_number")

    conta = db.buscar_conta_publica(conta_id)
    if not conta or conta["status"] != "RESERVADO" or conta["reservado_por"] != session["usuario_id"]:
        return jsonify({"erro": "Reserve a conta antes de pagar."}), 409

    codigo_pedido = gerar_codigo_pedido()
    pedido_id = db.criar_pedido(
        session["usuario_id"], conta_id, conta["preco"], "credit_card", codigo_pedido
    )

    payer = {"email": email}
    if identification_type and identification_number:
        payer["identification"] = {"type": identification_type, "number": identification_number}

    payment_data = {
        "transaction_amount": float(conta["preco"]),
        "token": card_token,
        "description": f"VaultPlay - {conta['titulo']}",
        "installments": int(installments),
        "payment_method_id": payment_method_id,
        "payer": payer,
        "notification_url": f"{Config.BACKEND_PUBLIC_URL}/api/webhook/mercadopago",
        "external_reference": codigo_pedido,
        "binary_mode": True,
    }

    request_options = mercadopago.config.RequestOptions()
    request_options.custom_headers = {"x-idempotency-key": str(uuid.uuid4())}

    try:
        result = sdk.payment().create(payment_data, request_options)
        payment = result["response"]
        if result["status"] not in (200, 201):
            raise RuntimeError(payment.get("message", "Erro desconhecido do Mercado Pago."))
    except Exception as e:
        app.logger.error(f"Falha ao criar pagamento com cartão (pedido {codigo_pedido}): {e}")
        db.atualizar_status_pedido(pedido_id, "CANCELADO")
        db.liberar_reserva(conta_id)
        return jsonify({"erro": "Pagamento recusado ou indisponível no momento. Tente novamente."}), 502

    db.atualizar_status_pedido(pedido_id, "PENDENTE", mp_payment_id=payment.get("id"))

    # Cartão pode aprovar na hora — se já veio approved, confirma a venda já aqui,
    # mas o webhook (idempotente) é a fonte de verdade em produção.
    if payment.get("status") == "approved":
        _confirmar_pagamento_aprovado(codigo_pedido, payment["id"])

    return jsonify({
        "codigo_pedido": codigo_pedido,
        "status": payment.get("status"),
        "status_detail": payment.get("status_detail"),
    })


def _confirmar_pagamento_aprovado(codigo_pedido, mp_payment_id):
    pedido = db.buscar_pedido(codigo_pedido=codigo_pedido)
    if not pedido or pedido["status"] == "APROVADO":
        return  # idempotência: já processado

    try:
        db.confirmar_venda(pedido["conta_id"], pedido["usuario_id"])
    except db.ContaIndisponivelError:
        # Pagamento foi aprovado no Mercado Pago, mas a conta já não era
        # mais dele (vendida por outro pedido, ou reserva expirou). Não
        # entrega, não marca como aprovado — só registra pra conferência
        # manual e eventual reembolso.
        db.registrar_log(pedido["usuario_id"], "CONFLITO_VENDA_DUPLA", f"pedido={codigo_pedido}")
        return

    db.atualizar_status_pedido(pedido["id"], "APROVADO", mp_payment_id=mp_payment_id)
    db.registrar_log(pedido["usuario_id"], "VENDA_APROVADA", f"pedido={codigo_pedido}")


@app.post("/api/webhook/mercadopago")
def webhook_mercadopago():
    """
    Notificação assíncrona do Mercado Pago. Regra de segurança do projeto:
    NUNCA confiar apenas no payload do webhook — sempre re-consultar o
    pagamento diretamente na API do Mercado Pago antes de liberar a entrega.
    """
    if not validar_assinatura_webhook(request, Config.MP_WEBHOOK_SECRET):
        app.logger.warning("Webhook com assinatura inválida — ignorado.")
        return jsonify({"erro": "assinatura inválida"}), 401

    payment_id = request.args.get("data.id") or (request.get_json(silent=True) or {}).get("data", {}).get("id")
    if not payment_id:
        return jsonify({"ok": True}), 200  # notificação irrelevante (ex: teste)

    try:
        result = sdk.payment().get(payment_id)
        payment = result["response"]
    except Exception as e:
        app.logger.error(f"Falha ao consultar pagamento {payment_id} no Mercado Pago: {e}")
        return jsonify({"erro": "Falha ao consultar pagamento."}), 502

    codigo_pedido = payment.get("external_reference")
    status = payment.get("status")

    pedido = db.buscar_pedido(codigo_pedido=codigo_pedido)
    if not pedido:
        return jsonify({"ok": True}), 200

    if status == "approved":
        _confirmar_pagamento_aprovado(codigo_pedido, payment_id)
    elif status in ("rejected", "cancelled"):
        db.liberar_reserva(pedido["conta_id"])
        db.atualizar_status_pedido(pedido["id"], "CANCELADO", mp_payment_id=payment_id)

    return jsonify({"ok": True})


@app.get("/api/orders/<codigo_pedido>/status")
@login_required
def status_pedido(codigo_pedido):
    """Front-end: usar em polling (ex: a cada 3s) na tela de PIX aguardando pagamento."""
    pedido = db.buscar_pedido(codigo_pedido=codigo_pedido)
    if not pedido or pedido["usuario_id"] != session["usuario_id"]:
        return jsonify({"erro": "Pedido não encontrado."}), 404

    # Rede de segurança: normalmente é o webhook do Mercado Pago que confirma
    # a venda. Mas se o webhook não chegar por qualquer motivo (URL do
    # back-end fora do ar no momento, timeout, assinatura mal configurada),
    # o pedido ficava PENDENTE pra sempre e o cliente nunca recebia a conta.
    # Aqui, enquanto o cliente está com a tela de pagamento aberta esperando,
    # a gente reconsulta o pagamento direto na API do Mercado Pago também.
    if pedido["status"] == "PENDENTE" and pedido.get("mp_payment_id"):
        try:
            result = sdk.payment().get(pedido["mp_payment_id"])
            payment = result["response"]
            mp_status = payment.get("status")
            if mp_status == "approved":
                _confirmar_pagamento_aprovado(codigo_pedido, pedido["mp_payment_id"])
                pedido = db.buscar_pedido(codigo_pedido=codigo_pedido)
            elif mp_status in ("rejected", "cancelled"):
                db.liberar_reserva(pedido["conta_id"])
                db.atualizar_status_pedido(pedido["id"], "CANCELADO", mp_payment_id=pedido["mp_payment_id"])
                pedido = db.buscar_pedido(codigo_pedido=codigo_pedido)
        except Exception as e:
            app.logger.warning(f"Reconciliação de status falhou p/ pedido {codigo_pedido}: {e}")

    return jsonify({"status": pedido["status"], "codigo_pedido": codigo_pedido})


@app.get("/api/orders/mine")
@login_required
def meus_pedidos():
    """
    Lista os pedidos do usuário logado, usada pela tela "Meus Pedidos" do
    front-end. Garante que o cliente sempre consiga voltar depois e ver
    o status da compra / resgatar os dados de acesso, mesmo que tenha
    fechado a aba de checkout antes do pagamento confirmar.
    """
    pedidos = db.listar_pedidos_usuario(session["usuario_id"])
    for p in pedidos:
        if p.get("criado_em"):
            p["criado_em"] = p["criado_em"].isoformat()
        if p.get("valor") is not None:
            p["valor"] = float(p["valor"])
    return jsonify(pedidos)


@app.get("/api/orders/<codigo_pedido>/credentials")
@login_required
def credenciais_pedido(codigo_pedido):
    """
    Entrega os dados de acesso da conta comprada. Só retorna dados se o
    pedido pertence ao usuário logado E está APROVADO.
    """
    pedido = db.buscar_pedido(codigo_pedido=codigo_pedido)
    if not pedido or pedido["usuario_id"] != session["usuario_id"]:
        return jsonify({"erro": "Pedido não encontrado."}), 404
    if pedido["status"] != "APROVADO":
        return jsonify({"erro": "Pagamento ainda não aprovado."}), 409

    cred = db.buscar_credenciais_criptografadas(pedido["conta_id"])
    if not cred:
        return jsonify({"erro": "Conta não encontrada."}), 404

    return jsonify({
        "login": decrypt_data(cred["login_criptografado"]),
        "senha": decrypt_data(cred["senha_criptografada"]),
    })


# ============================================================
# VENDER CONTA
# ============================================================
@app.post("/api/sell")
def enviar_anuncio():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"erro": "Content-Type deve ser application/json."}), 415
    email = (data.get("email") or "").strip()
    if not email:
        return jsonify({"erro": "Informe um e-mail de contato."}), 400

    db.criar_anuncio_venda(
        nome_jogo=data.get("game"),
        rank_nivel=data.get("rank"),
        preco_desejado=data.get("price"),
        email_contato=email,
        descricao=data.get("desc"),
    )
    return jsonify({"ok": True})


# ============================================================
# PAINEL ADMINISTRATIVO
# ============================================================
@app.get("/api/admin/accounts")
@admin_required
def admin_listar_contas():
    conn = db.get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT c.*, cat.nome AS jogo,
                   comprador.nome  AS comprador_nome,
                   comprador.email AS comprador_email,
                   ped.codigo_pedido AS pedido_codigo,
                   ped.atualizado_em AS vendido_em
              FROM contas c
              JOIN categorias cat ON cat.id = c.categoria_id
              LEFT JOIN pedidos ped
                     ON ped.conta_id = c.id AND ped.status = 'APROVADO'
              LEFT JOIN usuarios comprador
                     ON comprador.id = ped.usuario_id
             ORDER BY c.criado_em DESC
            """
        )
        rows = cur.fetchall()
    finally:
        conn.close()
    # nunca retornar login_criptografado/senha_criptografada crus para o admin por aqui
    for r in rows:
        r.pop("login_criptografado", None)
        r.pop("senha_criptografada", None)
        if r.get("vendido_em"):
            r["vendido_em"] = r["vendido_em"].isoformat()
    return jsonify(rows)


@app.post("/api/admin/accounts")
@admin_required
def admin_criar_conta():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"erro": "Content-Type deve ser application/json."}), 415

    obrigatorios = ["game", "title", "price", "login", "senha"]
    faltando = [campo for campo in obrigatorios if not data.get(campo)]
    if faltando:
        return jsonify({"erro": f"Campos obrigatórios ausentes: {', '.join(faltando)}"}), 400

    conn = db.get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT id FROM categorias WHERE nome = %s", (data["game"],))
        cat = cur.fetchone()
        if not cat:
            cur.execute("INSERT INTO categorias (nome) VALUES (%s)", (data["game"],))
            conn.commit()
            categoria_id = cur.lastrowid
        else:
            categoria_id = cat[0]

        cur.execute(
            """
            INSERT INTO contas (categoria_id, titulo, rank_nivel, nivel, qtd_skins, tier,
                                 preco, verificada, descricao, imagem, login_criptografado,
                                 senha_criptografada, status)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'DISPONIVEL')
            """,
            (
                categoria_id,
                data["title"],
                data.get("rank", "—"),
                data.get("level", 0),
                data.get("skins", 0),
                data.get("tier", "comum"),
                data["price"],
                1 if data.get("verified") else 0,
                data.get("desc", ""),
                data.get("imagem") or None,
                encrypt_data(data["login"]),
                encrypt_data(data["senha"]),
            ),
        )
        conn.commit()
        conta_id = cur.lastrowid
    finally:
        conn.close()

    db.registrar_log(session["usuario_id"], "CONTA_CRIADA", f"conta_id={conta_id}")
    return jsonify({"id": conta_id})


@app.put("/api/admin/accounts/<int:conta_id>")
@admin_required
def admin_atualizar_conta(conta_id):
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({"erro": "Content-Type deve ser application/json."}), 415
    campos, valores = [], []

    mapa_simples = ["titulo", "rank_nivel", "nivel", "qtd_skins", "tier", "preco", "verificada", "descricao", "imagem", "status"]
    for campo in mapa_simples:
        if campo in data:
            campos.append(f"{campo} = %s")
            valores.append(data[campo])

    if "login" in data:
        campos.append("login_criptografado = %s")
        valores.append(encrypt_data(data["login"]))
    if "senha" in data:
        campos.append("senha_criptografada = %s")
        valores.append(encrypt_data(data["senha"]))

    if not campos:
        return jsonify({"erro": "Nada para atualizar."}), 400

    valores.append(conta_id)
    conn = db.get_connection()
    try:
        cur = conn.cursor()
        cur.execute(f"UPDATE contas SET {', '.join(campos)} WHERE id = %s", valores)
        conn.commit()
    finally:
        conn.close()

    db.registrar_log(session["usuario_id"], "CONTA_ATUALIZADA", f"conta_id={conta_id}")
    return jsonify({"ok": True})


@app.delete("/api/admin/accounts/<int:conta_id>")
@admin_required
def admin_excluir_conta(conta_id):
    try:
        apagou = db.excluir_conta(conta_id)
    except db.ContaVinculadaAPedidoError as e:
        return jsonify({"erro": str(e)}), 409

    if not apagou:
        return jsonify({"erro": "Conta não encontrada."}), 404

    db.registrar_log(session["usuario_id"], "CONTA_EXCLUIDA", f"conta_id={conta_id}")
    return jsonify({"ok": True})


ALLOWED_IMAGE_MIMETYPES = {"image/jpeg", "image/png", "image/webp", "image/gif"}
MAX_IMAGE_SIZE_BYTES = 5 * 1024 * 1024  # 5 MB


@app.post("/api/admin/upload-image")
@admin_required
def admin_upload_imagem():
    """
    Recebe um arquivo de imagem (multipart/form-data, campo "file"), envia
    pro Cloudinary e devolve a URL pública permanente. O front-end salva essa
    URL no campo `imagem` da conta (via POST/PUT /api/admin/accounts).
    """
    arquivo = request.files.get("file")
    if not arquivo or arquivo.filename == "":
        return jsonify({"erro": "Nenhum arquivo enviado."}), 400

    if arquivo.mimetype not in ALLOWED_IMAGE_MIMETYPES:
        return jsonify({"erro": "Formato inválido. Envie JPG, PNG, WEBP ou GIF."}), 400

    arquivo.seek(0, os.SEEK_END)
    tamanho = arquivo.tell()
    arquivo.seek(0)
    if tamanho > MAX_IMAGE_SIZE_BYTES:
        return jsonify({"erro": "Imagem muito grande (máximo de 5MB)."}), 400

    try:
        resultado = cloudinary.uploader.upload(
            arquivo,
            folder="vaultplay/contas",
            resource_type="image",
        )
    except Exception as e:
        app.logger.error(f"Falha no upload pro Cloudinary: {e}")
        return jsonify({"erro": f"Falha ao enviar a imagem: {e}"}), 502

    url = resultado.get("secure_url")
    db.registrar_log(session["usuario_id"], "IMAGEM_ENVIADA", url or "")
    return jsonify({"url": url})


@app.get("/api/admin/orders")
@admin_required
def admin_listar_pedidos():
    conn = db.get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT p.*, u.email AS comprador_email, c.titulo AS conta_titulo
              FROM pedidos p
              JOIN usuarios u ON u.id = p.usuario_id
              JOIN contas c ON c.id = p.conta_id
             ORDER BY p.criado_em DESC
            """
        )
        return jsonify(cur.fetchall())
    finally:
        conn.close()


@app.get("/api/admin/sell-requests")
@admin_required
def admin_listar_anuncios():
    conn = db.get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT * FROM contas_para_venda ORDER BY criado_em DESC")
        return jsonify(cur.fetchall())
    finally:
        conn.close()


@app.post("/api/admin/sell-requests/<int:anuncio_id>/approve")
@admin_required
def admin_aprovar_anuncio(anuncio_id):
    conn = db.get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE contas_para_venda SET status = 'APROVADO' WHERE id = %s",
            (anuncio_id,),
        )
        conn.commit()
    finally:
        conn.close()
    db.registrar_log(session["usuario_id"], "ANUNCIO_APROVADO", f"anuncio_id={anuncio_id}")
    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "false").lower() == "true", port=5000)
