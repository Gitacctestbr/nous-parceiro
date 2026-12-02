"""Retry com teto + alerta nos despachantes de remarcacao e lembretes (Plano NOUS 2026)

Revision ID: 025_retry_remarcacao_lembretes
Revises: 024_edicao_call
Create Date: 2026-08-06

Motivacao (auditoria do Plano NOUS 2026, 04/08):
    Duas falhas silenciosas nos despachantes secundarios, verificadas em codigo:

    (a) Remarcacao: `tentativa_remarcacao` nao tinha contador de tentativas.
        Falha tecnica de envio deixava a tentativa `pendente` e o ciclo de 30s
        retentava PRA SEMPRE, sem teto, sem backoff e sem alerta. O lead em
        recuperacao podia ficar dias sem receber a cobranca do dia e ninguem
        ficava sabendo.

    (b) Lembrete de convite: `lembrete_convite.tentativas_envio` ja existia
        (migration 014) e o codigo ja marcava `falhou` na 3a falha, mas o
        esgotamento ficava SO no logger.error. Nenhum AlertaHumano, nenhuma
        notificacao no WhatsApp do gestor.

    Esta migration prepara o schema pro fix. O codigo copia o padrao ja
    aprovado do dispatcher de macros: MAX_TENTATIVAS=3, backoff de 2min x
    tentativa empurrando o proprio previsto_para (sem coluna nova de retry,
    padrao da casa nos 4 despachantes), falha definitiva vira alerta +
    notificacao via notificar_alerta.

O que muda no schema:
    1. tentativa_remarcacao.tentativas_envio SMALLINT NOT NULL DEFAULT 0
       (mesmo shape da 014 pro lembrete_convite).
    2. ck_tentativa_estado passa a aceitar 'falhou' (falha TECNICA esgotada).
       'cancelada' continua reservada pra falha de CONFIGURACAO (sem macro
       ativa, render quebrado, call ou lead inexistente): semanticas distintas,
       mesmo vocabulario de macro_agendada e lembrete_convite.
    3. ck_alerta_tipo ganha 'falha_envio_remarcacao' e 'falha_envio_lembrete'.
       Tipos proprios (em vez de reusar 'falha_envio_macro') deixam o painel
       de alertas e as metricas filtrarem por origem sem parsear payload.

ORDEM DE DEPLOY (obrigatoria):
    A migration roda ANTES do codigo novo. Ela e segura com o codigo velho no
    ar porque (i) a coluna nova tem server_default 0 e o ORM velho nem a
    seleciona, e (ii) os CHECKs sao apenas AMPLIADOS e o codigo velho nunca
    escreve os valores novos. Ja o codigo novo EXIGE a 025 aplicada: o ORM
    passa a selecionar tentativas_envio e quebraria no SELECT sem a coluna.
    Regra de deploy do CLAUDE.md do Nous: aplicar o DDL com a fila de envios
    vazia, porque ALTER TABLE pega AccessExclusiveLock em tentativa_remarcacao
    e alerta_humano e colide com o ciclo de 30s do dispatcher (deadlock 31/07).

Downgrade:
    Nunca DELETE (historico e sagrado). Alertas dos 2 tipos novos viram 'outro'
    preservando tipo_original no payload (padrao da 019); tentativas 'falhou'
    viram 'cancelada' (que nunca redispara) antes de restaurar o CHECK antigo.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "025_retry_remarcacao_lembretes"
down_revision: Union[str, None] = "024_edicao_call"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Estados de tentativa_remarcacao (padrao da 011: tupla antiga + tupla nova)
ESTADOS_ANTIGO = (
    "pendente", "enviada", "respondida", "cancelada", "ultima_esgotada", "pausada",
)
ESTADOS_NOVO = (
    "pendente", "enviada", "respondida", "cancelada", "ultima_esgotada", "pausada",
    "falhou",
)

# Tipos de alerta_humano (padrao literal da 019)
TIPOS_NOVO = (
    "'objecao','pediu_humano','midia_nao_texto','link_suspeito',"
    "'cap_turnos','reagendamento_pediu_horario','no_show_marcado',"
    "'lead_perdido','outro',"
    "'lead_confirmou','pre_call_sem_confirmacao','lead_nao_entrou_grupo',"
    "'chip_desconectado','falha_envio_macro','falha_criacao_grupo',"
    "'falha_envio_remarcacao','falha_envio_lembrete'"
)
TIPOS_ANTIGO = (
    "'objecao','pediu_humano','midia_nao_texto','link_suspeito',"
    "'cap_turnos','reagendamento_pediu_horario','no_show_marcado',"
    "'lead_perdido','outro',"
    "'lead_confirmou','pre_call_sem_confirmacao','lead_nao_entrou_grupo',"
    "'chip_desconectado','falha_envio_macro','falha_criacao_grupo'"
)


def upgrade() -> None:
    # ---- tentativa_remarcacao ganha contador de tentativas (shape da 014) ----
    op.add_column(
        "tentativa_remarcacao",
        sa.Column(
            "tentativas_envio", sa.SmallInteger(),
            nullable=False, server_default=sa.text("0"),
        ),
    )

    # ---- tentativa_remarcacao.estado aceita 'falhou' ----
    op.drop_constraint("ck_tentativa_estado", "tentativa_remarcacao", type_="check")
    op.create_check_constraint(
        "ck_tentativa_estado", "tentativa_remarcacao",
        f"estado IN {ESTADOS_NOVO}",
    )

    # ---- alerta_humano.tipo aceita os 2 tipos novos ----
    op.drop_constraint("ck_alerta_tipo", "alerta_humano", type_="check")
    op.create_check_constraint(
        "ck_alerta_tipo", "alerta_humano", f"tipo IN ({TIPOS_NOVO})",
    )


def downgrade() -> None:
    # Alertas dos tipos novos violariam o CHECK antigo. Reclassifica como
    # 'outro' preservando o tipo original no payload (padrao da 019).
    op.execute(
        "UPDATE alerta_humano SET "
        "payload = COALESCE(payload, '{}'::jsonb) || "
        "jsonb_build_object('tipo_original', tipo), "
        "tipo = 'outro' "
        "WHERE tipo IN ('falha_envio_remarcacao', 'falha_envio_lembrete')"
    )
    op.drop_constraint("ck_alerta_tipo", "alerta_humano", type_="check")
    op.create_check_constraint(
        "ck_alerta_tipo", "alerta_humano", f"tipo IN ({TIPOS_ANTIGO})",
    )

    # Tentativa 'falhou' violaria o CHECK antigo. Vira 'cancelada' (que nunca
    # redispara). Sem DELETE: historico e sagrado; perda semantica deliberada.
    op.execute(
        "UPDATE tentativa_remarcacao SET estado = 'cancelada' WHERE estado = 'falhou'"
    )
    op.drop_constraint("ck_tentativa_estado", "tentativa_remarcacao", type_="check")
    op.create_check_constraint(
        "ck_tentativa_estado", "tentativa_remarcacao",
        f"estado IN {ESTADOS_ANTIGO}",
    )
    op.drop_column("tentativa_remarcacao", "tentativas_envio")
