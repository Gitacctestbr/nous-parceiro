"""Tipo de alerta 'chip_desconectado' — quebra o catch-22 do canal de alerta

Revision ID: 019_alerta_chip_desconectado
Revises: 018_call_tipo_comparecimento
Create Date: 2026-07-08

Motivacao (incidente 2026-07-06):
    O chip nous-prod ficou 1,5 dia preso em state='connecting' e NENHUM alerta
    chegou ao gestor — a cadencia de todas as calls parou em silencio, e ele
    so descobriu quando uma operacao manual falhou.

    O tipo 'chip_desconectado' existia nos CHECKs das migrations 001/002 como
    plano, mas foi removido na reforma do sistema de alertas (008/014) e nunca
    implementado. Esta migration o recoloca; o codigo que o dispara e o
    services/chip_monitor.py (novo), acionado pelo _job_dispatcher.

    O alerta e criado no BANCO mesmo com o chip caido (nao depende do WhatsApp),
    entao o frontend consegue exibir o banner/alerta. A notificacao out-of-band
    (webhook ALERT_WEBHOOK_URL) e responsabilidade do chip_monitor.

    Indice parcial ix_alerta_chip_aberto: garante lookup O(1) do alerta aberto
    (idempotencia do monitor — 1 alerta por queda, nao 1 por ciclo de 30s).
"""
from typing import Sequence, Union

from alembic import op


revision: str = "019_alerta_chip_desconectado"
down_revision: Union[str, None] = "018_call_tipo_comparecimento"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TIPOS_NOVO = (
    "'objecao','pediu_humano','midia_nao_texto','link_suspeito',"
    "'cap_turnos','reagendamento_pediu_horario','no_show_marcado',"
    "'lead_perdido','outro',"
    "'lead_confirmou','pre_call_sem_confirmacao','lead_nao_entrou_grupo',"
    "'chip_desconectado','falha_envio_macro','falha_criacao_grupo'"
)
TIPOS_ANTIGO = (
    "'objecao','pediu_humano','midia_nao_texto','link_suspeito',"
    "'cap_turnos','reagendamento_pediu_horario','no_show_marcado',"
    "'lead_perdido','outro',"
    "'lead_confirmou','pre_call_sem_confirmacao','lead_nao_entrou_grupo'"
)


def upgrade() -> None:
    op.drop_constraint("ck_alerta_tipo", "alerta_humano", type_="check")
    op.create_check_constraint(
        "ck_alerta_tipo", "alerta_humano", f"tipo IN ({TIPOS_NOVO})",
    )
    # Lookup rapido do alerta de chip em aberto (call_id e NULL nesses alertas)
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_alerta_chip_aberto "
        "ON alerta_humano (created_at) "
        "WHERE tipo = 'chip_desconectado' AND resolvido_em IS NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_alerta_chip_aberto")
    # Alertas dos tipos novos violariam o CHECK antigo — reclassifica como 'outro'
    op.execute(
        "UPDATE alerta_humano SET "
        "payload = COALESCE(payload, '{}'::jsonb) || "
        "jsonb_build_object('tipo_original', tipo), "
        "tipo = 'outro' "
        "WHERE tipo IN ('chip_desconectado', 'falha_envio_macro', 'falha_criacao_grupo')"
    )
    op.drop_constraint("ck_alerta_tipo", "alerta_humano", type_="check")
    op.create_check_constraint(
        "ck_alerta_tipo", "alerta_humano", f"tipo IN ({TIPOS_ANTIGO})",
    )
