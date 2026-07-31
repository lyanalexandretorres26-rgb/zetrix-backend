"""
db_helper.py
============
Camada de acesso ao MySQL. Concentra:
  - Pool de conexões
  - Prevenção de venda dupla via transação + SELECT ... FOR UPDATE
  - Expiração automática de reservas com PIX/pagamento vencido
  - Consultas do catálogo (usando o índice composto categoria_id+status)
"""

import mysql.connector
from mysql.connector import pooling
from datetime import datetime, timedelta

from config import Config

_pool = pooling.MySQLConnectionPool(
    pool_name="vaultplay_pool",
    pool_size=10,
    host=Config.DB_HOST,
    port=Config.DB_PORT,
    user=Config.DB_USER,
    password=Config.DB_PASSWORD,
    database=Config.DB_NAME,
    autocommit=False,
)


def get_connection():
    """
    Pega uma conexão do pool, mas antes valida se ela ainda está viva.
    Sem isso, se o servidor MySQL fechar uma conexão parada (comum em
    planos gratuitos/baratos, por wait_timeout), o pool continua
    entregando essa conexão "morta" e a primeira query quebra com
    'Lost connection to MySQL server during query' — o que travava a
    requisição inteira até dar 504.
    """
    conn = _pool.get_connection()
    try:
        conn.ping(reconnect=True, attempts=1, delay=0)
    except mysql.connector.Error:
        # não deu pra reaproveitar: fecha e pega outra do pool
        try:
            conn.close()
        except mysql.connector.Error:
            pass
        conn = _pool.get_connection()
    return conn


# ------------------------------------------------------------
# Expiração automática de reservas (PIX/pagamento não concluído)
# ------------------------------------------------------------
def release_expired_reservations():
    """
    Devolve para DISPONIVEL toda conta RESERVADO cujo prazo
    (data_expiracao_reserva) já passou. Chamada antes de qualquer
    leitura do catálogo e antes de cada tentativa de reserva.

    IMPORTANTE: também marca como EXPIRADO qualquer pedido PENDENTE
    ligado a essas contas. Antes disso, se o cliente abandonava o
    checkout (ou o webhook do Mercado Pago nunca chegava), a conta
    voltava a ficar visível na vitrine normalmente, mas o pedido dele
    ficava PENDENTE pra sempre — e a tela "Meus Pedidos" nunca mostrava
    que aquela compra tinha sido perdida/expirada.
    """
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT id FROM contas
             WHERE status = 'RESERVADO'
               AND data_expiracao_reserva IS NOT NULL
               AND data_expiracao_reserva < NOW()
            """
        )
        expiradas = [row["id"] for row in cur.fetchall()]

        if expiradas:
            placeholders = ",".join(["%s"] * len(expiradas))
            cur.execute(
                f"""
                UPDATE contas
                   SET status = 'DISPONIVEL',
                       reservado_por = NULL,
                       data_expiracao_reserva = NULL
                 WHERE id IN ({placeholders})
                """,
                expiradas,
            )
            cur.execute(
                f"""
                UPDATE pedidos
                   SET status = 'EXPIRADO'
                 WHERE conta_id IN ({placeholders})
                   AND status = 'PENDENTE'
                """,
                expiradas,
            )
        conn.commit()
    finally:
        conn.close()


# ------------------------------------------------------------
# Catálogo (usa o índice composto categoria_id + status)
# ------------------------------------------------------------
def listar_contas_disponiveis(categoria_nome=None, tiers=None, preco_min=None,
                               preco_max=None, apenas_verificadas=False,
                               busca=None, ordenacao="relevance"):
    """
    Lista as contas da vitrine pública. Inclui tanto DISPONIVEL quanto
    VENDIDO (pra a conta vendida continuar aparecendo no catálogo, só que
    com layout diferente no front-end) — RESERVADO fica de fora, porque
    é um estado transitório de alguém no meio do checkout.
    """
    release_expired_reservations()

    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        sql = """
            SELECT c.id, c.titulo, c.rank_nivel, c.nivel, c.qtd_skins, c.tier,
                   c.preco, c.verificada, c.descricao, c.imagem, c.status,
                   cat.nome AS jogo, cat.icone
              FROM contas c
              JOIN categorias cat ON cat.id = c.categoria_id
             WHERE (
                    c.status = 'DISPONIVEL'
                 OR (c.status = 'VENDIDO' AND c.atualizado_em > (NOW() - INTERVAL 20 MINUTE))
             )
        """
        params = []

        if categoria_nome and categoria_nome != "Todos":
            sql += " AND cat.nome = %s"
            params.append(categoria_nome)

        if tiers:
            placeholders = ",".join(["%s"] * len(tiers))
            sql += f" AND c.tier IN ({placeholders})"
            params.extend(tiers)

        if preco_min is not None:
            sql += " AND c.preco >= %s"
            params.append(preco_min)

        if preco_max is not None:
            sql += " AND c.preco <= %s"
            params.append(preco_max)

        if apenas_verificadas:
            sql += " AND c.verificada = 1"

        if busca:
            sql += " AND (c.titulo LIKE %s OR cat.nome LIKE %s OR c.rank_nivel LIKE %s)"
            like = f"%{busca}%"
            params.extend([like, like, like])

        # Vendidas sempre por último, independente da ordenação escolhida
        if ordenacao == "price-asc":
            sql += " ORDER BY (c.status = 'VENDIDO') ASC, c.preco ASC"
        elif ordenacao == "price-desc":
            sql += " ORDER BY (c.status = 'VENDIDO') ASC, c.preco DESC"
        else:
            sql += " ORDER BY (c.status = 'VENDIDO') ASC, c.criado_em DESC"

        cur.execute(sql, params)
        return cur.fetchall()
    finally:
        conn.close()


def buscar_conta_publica(conta_id):
    """Retorna os dados públicos de uma conta (sem login/senha)."""
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT c.id, c.titulo, c.rank_nivel, c.nivel, c.qtd_skins, c.tier,
                   c.preco, c.verificada, c.descricao, c.imagem, c.status, c.reservado_por, cat.nome AS jogo
              FROM contas c
              JOIN categorias cat ON cat.id = c.categoria_id
             WHERE c.id = %s
            """,
            (conta_id,),
        )
        return cur.fetchone()
    finally:
        conn.close()


# ------------------------------------------------------------
# Reserva de conta — impede venda dupla com SELECT ... FOR UPDATE
# ------------------------------------------------------------
class ContaIndisponivelError(Exception):
    pass


def reservar_conta(conta_id: int, usuario_id: int):
    """
    Reserva uma conta para um usuário dentro de uma transação exclusiva.
    Usa SELECT ... FOR UPDATE para travar a linha e impedir que duas
    pessoas reservem/comprem a mesma conta ao mesmo tempo.
    """
    release_expired_reservations()

    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        conn.start_transaction()

        cur.execute(
            "SELECT id, status FROM contas WHERE id = %s FOR UPDATE",
            (conta_id,),
        )
        conta = cur.fetchone()

        if not conta or conta["status"] != "DISPONIVEL":
            conn.rollback()
            raise ContaIndisponivelError("Esta conta não está mais disponível.")

        expira_em = datetime.utcnow() + timedelta(minutes=Config.RESERVATION_MINUTES)
        cur.execute(
            """
            UPDATE contas
               SET status = 'RESERVADO',
                   reservado_por = %s,
                   data_expiracao_reserva = %s
             WHERE id = %s
            """,
            (usuario_id, expira_em, conta_id),
        )
        conn.commit()
        return expira_em
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def confirmar_venda(conta_id: int, usuario_id: int):
    """
    Marca a conta como VENDIDO definitivamente. Só deve ser chamada
    depois que o webhook do Mercado Pago confirmar status == approved.

    usuario_id: quem é o dono do pedido que está sendo confirmado. Serve
    de segunda trava contra venda dupla: se a conta já foi vendida por
    outro pedido, ou se a reserva expirou e passou pra outro comprador
    enquanto esse pagamento estava em andamento, recusa em vez de sobrescrever.
    """
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        conn.start_transaction()

        cur.execute(
            "SELECT id, status, reservado_por FROM contas WHERE id = %s FOR UPDATE",
            (conta_id,),
        )
        conta = cur.fetchone()

        if not conta:
            conn.rollback()
            raise ContaIndisponivelError("Conta não encontrada.")

        if conta["status"] == "VENDIDO":
            conn.rollback()
            raise ContaIndisponivelError("Esta conta já havia sido vendida por outro pedido.")

        if conta["status"] == "RESERVADO" and conta["reservado_por"] != usuario_id:
            conn.rollback()
            raise ContaIndisponivelError("A reserva expirou e a conta foi para outro comprador.")

        cur.execute(
            "UPDATE contas SET status = 'VENDIDO' WHERE id = %s",
            (conta_id,),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def liberar_reserva(conta_id: int):
    """Devolve a conta para DISPONIVEL (ex: pagamento cancelado/rejeitado)."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE contas
               SET status = 'DISPONIVEL', reservado_por = NULL, data_expiracao_reserva = NULL
             WHERE id = %s AND status = 'RESERVADO'
            """,
            (conta_id,),
        )
        conn.commit()
    finally:
        conn.close()


def buscar_credenciais_criptografadas(conta_id: int):
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            "SELECT login_criptografado, senha_criptografada FROM contas WHERE id = %s",
            (conta_id,),
        )
        return cur.fetchone()
    finally:
        conn.close()


class ContaVinculadaAPedidoError(Exception):
    pass


def excluir_conta(conta_id: int) -> bool:
    """
    Remove definitivamente uma conta do catálogo.
    Retorna True se apagou, False se a conta não existia.

    Se a conta já tiver pedidos vinculados (fk_pedidos_conta), o MySQL recusa
    o DELETE por causa da foreign key — nesse caso levantamos um erro amigável
    em vez de deixar o IntegrityError estourar cru pro front-end.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        try:
            cur.execute("DELETE FROM contas WHERE id = %s", (conta_id,))
            conn.commit()
            return cur.rowcount > 0
        except mysql.connector.errors.IntegrityError:
            conn.rollback()
            raise ContaVinculadaAPedidoError(
                "Essa conta já tem pedidos vinculados no histórico e não pode ser "
                "excluída. Se quiser tirá-la do catálogo, marque o status como "
                "VENDIDO/RESERVADO em vez de excluir."
            )
    finally:
        conn.close()


# ------------------------------------------------------------
# Pedidos
# ------------------------------------------------------------
def criar_pedido(usuario_id, conta_id, valor, forma_pagamento, codigo_pedido,
                  mp_preference_id=None):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO pedidos (usuario_id, conta_id, valor, forma_pagamento,
                                  status, codigo_pedido, mp_preference_id)
            VALUES (%s, %s, %s, %s, 'PENDENTE', %s, %s)
            """,
            (usuario_id, conta_id, valor, forma_pagamento, codigo_pedido, mp_preference_id),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def atualizar_status_pedido(pedido_id, status, mp_payment_id=None):
    conn = get_connection()
    try:
        cur = conn.cursor()
        if mp_payment_id:
            cur.execute(
                "UPDATE pedidos SET status = %s, mp_payment_id = %s WHERE id = %s",
                (status, mp_payment_id, pedido_id),
            )
        else:
            cur.execute("UPDATE pedidos SET status = %s WHERE id = %s", (status, pedido_id))
        conn.commit()
    finally:
        conn.close()


def buscar_pedido(pedido_id=None, mp_payment_id=None, codigo_pedido=None):
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        if pedido_id:
            cur.execute("SELECT * FROM pedidos WHERE id = %s", (pedido_id,))
        elif mp_payment_id:
            cur.execute("SELECT * FROM pedidos WHERE mp_payment_id = %s", (mp_payment_id,))
        elif codigo_pedido:
            cur.execute("SELECT * FROM pedidos WHERE codigo_pedido = %s", (codigo_pedido,))
        else:
            return None
        return cur.fetchone()
    finally:
        conn.close()


def listar_pedidos_usuario(usuario_id: int):
    """
    Pedidos do próprio comprador, do mais recente para o mais antigo.
    Usado pela tela "Meus Pedidos" no front-end, para o cliente conseguir
    ver o status da compra e resgatar os dados de acesso a qualquer
    momento — mesmo que tenha fechado a aba de checkout antes do
    pagamento confirmar.
    """
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT p.codigo_pedido, p.status, p.valor, p.forma_pagamento, p.criado_em,
                   c.titulo AS conta_titulo, cat.nome AS jogo
              FROM pedidos p
              JOIN contas c ON c.id = p.conta_id
              JOIN categorias cat ON cat.id = c.categoria_id
             WHERE p.usuario_id = %s
             ORDER BY p.criado_em DESC
            """,
            (usuario_id,),
        )
        return cur.fetchall()
    finally:
        conn.close()


# ------------------------------------------------------------
# Formulário "Vender conta"
# ------------------------------------------------------------
def criar_anuncio_venda(nome_jogo, rank_nivel, preco_desejado, email_contato, descricao):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO contas_para_venda (nome_jogo, rank_nivel, preco_desejado, email_contato, descricao)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (nome_jogo, rank_nivel, preco_desejado, email_contato, descricao),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


# ------------------------------------------------------------
# Auditoria
# ------------------------------------------------------------
def registrar_log(usuario_id, acao, detalhes=""):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO admin_logs (usuario_id, acao, detalhes) VALUES (%s, %s, %s)",
            (usuario_id, acao, detalhes),
        )
        conn.commit()
    finally:
        conn.close()
