-- ============================================================
-- schema.sql — VaultPlay
-- Banco de dados MySQL para o marketplace de contas de jogos.
-- ============================================================

CREATE DATABASE IF NOT EXISTS vaultplay
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

USE vaultplay;

-- ------------------------------------------------------------
-- Usuários (compradores, vendedores e admins)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS usuarios (
  id              INT AUTO_INCREMENT PRIMARY KEY,
  nome            VARCHAR(150) NOT NULL,
  email           VARCHAR(190) NOT NULL UNIQUE,
  senha_hash      VARCHAR(255) NOT NULL,
  is_admin        TINYINT(1) NOT NULL DEFAULT 0,
  criado_em       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- ------------------------------------------------------------
-- Categorias (jogos) — usada para o índice composto pedido
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS categorias (
  id      INT AUTO_INCREMENT PRIMARY KEY,
  nome    VARCHAR(80) NOT NULL UNIQUE,
  icone   VARCHAR(10) DEFAULT '🎮'
) ENGINE=InnoDB;

-- ------------------------------------------------------------
-- Contas de jogos (o "produto" do catálogo)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contas (
  id                      INT AUTO_INCREMENT PRIMARY KEY,
  categoria_id            INT NOT NULL,
  titulo                  VARCHAR(180) NOT NULL,
  rank_nivel              VARCHAR(60)  DEFAULT '—',
  nivel                   INT DEFAULT 0,
  qtd_skins               INT DEFAULT 0,
  tier                    ENUM('comum','raro','epico','lendario') NOT NULL DEFAULT 'comum',
  preco                   DECIMAL(10,2) NOT NULL,
  verificada              TINYINT(1) NOT NULL DEFAULT 0,
  descricao               TEXT,

  -- Dados sensíveis SEMPRE criptografados (Fernet) antes de gravar — ver crypto_helper.py
  login_criptografado     VARCHAR(512) NOT NULL,
  senha_criptografada     VARCHAR(512) NOT NULL,

  status                  ENUM('DISPONIVEL','RESERVADO','VENDIDO') NOT NULL DEFAULT 'DISPONIVEL',
  reservado_por           INT NULL,
  data_expiracao_reserva  TIMESTAMP NULL,

  criado_em               TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  atualizado_em           TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_contas_categoria FOREIGN KEY (categoria_id) REFERENCES categorias(id),
  CONSTRAINT fk_contas_reservado_por FOREIGN KEY (reservado_por) REFERENCES usuarios(id)
) ENGINE=InnoDB;

-- Índice composto exigido: acelera a busca da vitrine por jogo + status
CREATE INDEX idx_categoria_status ON contas (categoria_id, status);

-- ------------------------------------------------------------
-- Pedidos / pagamentos (ligados ao Mercado Pago)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS pedidos (
  id                INT AUTO_INCREMENT PRIMARY KEY,
  usuario_id        INT NOT NULL,
  conta_id          INT NOT NULL,
  valor             DECIMAL(10,2) NOT NULL,
  forma_pagamento   VARCHAR(30) NOT NULL,          -- pix | credit_card | boleto
  status            ENUM('PENDENTE','APROVADO','CANCELADO','EXPIRADO') NOT NULL DEFAULT 'PENDENTE',
  mp_payment_id     VARCHAR(64),                   -- id do pagamento no Mercado Pago
  mp_preference_id  VARCHAR(64),
  codigo_pedido     VARCHAR(20) NOT NULL UNIQUE,   -- ex: VP-482913
  criado_em         TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  atualizado_em     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

  CONSTRAINT fk_pedidos_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id),
  CONSTRAINT fk_pedidos_conta FOREIGN KEY (conta_id) REFERENCES contas(id)
) ENGINE=InnoDB;

CREATE INDEX idx_pedidos_status ON pedidos (status);
CREATE INDEX idx_pedidos_mp_payment ON pedidos (mp_payment_id);

-- ------------------------------------------------------------
-- Anúncios recebidos pelo formulário "Vender conta"
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS contas_para_venda (
  id              INT AUTO_INCREMENT PRIMARY KEY,
  nome_jogo       VARCHAR(80) NOT NULL,
  rank_nivel      VARCHAR(60),
  preco_desejado  DECIMAL(10,2),
  email_contato   VARCHAR(190) NOT NULL,
  descricao       TEXT,
  status          ENUM('PENDENTE','APROVADO','REJEITADO') NOT NULL DEFAULT 'PENDENTE',
  criado_em       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

-- ------------------------------------------------------------
-- Auditoria (ações administrativas e eventos sensíveis)
-- ------------------------------------------------------------
CREATE TABLE IF NOT EXISTS admin_logs (
  id           INT AUTO_INCREMENT PRIMARY KEY,
  usuario_id   INT NULL,
  acao         VARCHAR(80) NOT NULL,
  detalhes     TEXT,
  criado_em    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

  CONSTRAINT fk_logs_usuario FOREIGN KEY (usuario_id) REFERENCES usuarios(id)
) ENGINE=InnoDB;

-- ------------------------------------------------------------
-- Seed inicial de categorias (mesmos jogos do front-end)
-- ------------------------------------------------------------
INSERT IGNORE INTO categorias (nome, icone) VALUES
  ('Valorant','🎯'), ('League of Legends','⚔️'), ('CS2','🔫'),
 ('Fortnite','🪂'), ('Free Fire','🔥'), ('Genshin Impact','⚡'),
 ('Roblox','🧱'), ('Minecraft','⛏️'),
 ('Rockstar','🤠'), ('Xbox Game Pass','🎮'), ('Clash Royale','👑'),
 ('Rainbow Six','🛡️'), ('Rocket League','🚀'), ('Brawl Stars','⭐'),
 ('EA FC','⚽'), ('Standoff 2','💣');
