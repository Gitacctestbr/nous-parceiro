"""Mensagem livre: texto pra qualquer numero, com ou sem cadastro no Nous.

Porta de entrada do facilitador do dia a dia (skill mnemosine). Nao dispara
aqui: so agenda. Quem envia e o dispatcher (`processar_ciclo_livres`), que
respeita chip online, rate-limit anti-ban e backoff.

A confirmacao humana e do lado de quem chama (mnemosine: ficha com o numero
formatado + texto inteiro a vista, "confirmo", e a aprovacao no celular).
"""
import logging
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models.mensagem_livre import MensagemLivre
from app.schemas.mensagem_livre import (
    MensagemLivreCreate,
    MensagemLivreCriada,
    MensagemLivreOut,
)
from app.services.numero_whatsapp import NumeroInvalido, normalizar


logger = logging.getLogger("nous.mensagens_livres")

router = APIRouter(prefix="/api/mensagens-livres", tags=["mensagens-livres"])

# Anti disparo duplo: mesma mensagem pro mesmo numero vencendo perto disso = 409
JANELA_DUPLICATA = timedelta(minutes=10)


def _resolver_quando(q: str) -> datetime:
    """'agora' -> now UTC. ISO com fuso -> UTC. ISO sem fuso -> assume Brasilia."""
    q = (q or "agora").strip()
    if q.lower() == "agora":
        return datetime.now(timezone.utc)
    try:
        dt = datetime.fromisoformat(q.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail="quando invalido: use 'agora' ou ISO 8601 com fuso, ex 2026-07-27T09:00:00-03:00",
        )
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("America/Sao_Paulo"))
    return dt.astimezone(timezone.utc)


@router.post("", response_model=MensagemLivreCriada, status_code=201)
def criar_mensagem_livre(body: MensagemLivreCreate, db: Session = Depends(get_db)):
    """Agenda uma mensagem pra um numero qualquer (agora ou em horario marcado)."""
    try:
        num = normalizar(body.numero)
    except NumeroInvalido as e:
        # 422: o numero e o unico dado sem rede de seguranca aqui, entao a
        # recusa vem com o motivo legivel pra virar texto na ficha.
        raise HTTPException(status_code=422, detail=f"Numero invalido: {e}")

    previsto_para = _resolver_quando(body.quando)

    # Nao deixar agendar pro passado por engano de fuso (ex: mandar 05:30 as
    # 09:00 disparia AGORA, sem o gestor perceber). Toleramos 2min de folga
    # pra 'agora' e pra relogio levemente dessincronizado.
    if previsto_para < datetime.now(timezone.utc) - timedelta(minutes=2):
        raise HTTPException(
            status_code=422,
            detail=(
                f"O horario {previsto_para.astimezone(ZoneInfo('America/Sao_Paulo')).strftime('%d/%m %H:%M')} "
                "ja passou. Se quer mandar imediatamente, use 'agora'."
            ),
        )

    # Anti disparo duplo na PORTA (mesma regra da avulsa, 022): retry de rede ou
    # duplo "confirmo" criaria 2 linhas identicas e a pessoa receberia 2x.
    duplicada = db.scalar(
        select(MensagemLivre).where(
            MensagemLivre.numero_destino == num.numero,
            MensagemLivre.texto == body.texto,
            MensagemLivre.estado == "pendente",
            MensagemLivre.previsto_para >= previsto_para - JANELA_DUPLICATA,
            MensagemLivre.previsto_para <= previsto_para + JANELA_DUPLICATA,
        )
    )
    if duplicada:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Ja existe mensagem PENDENTE identica pro {num.formatado} prevista pra "
                f"{duplicada.previsto_para.isoformat()}. Enviar de novo seria disparo duplo. "
                "Se for intencional, mude o texto ou o horario."
            ),
        )

    livre = MensagemLivre(
        numero_destino=num.numero,
        nome_referencia=(body.nome_referencia or "").strip() or None,
        texto=body.texto,
        previsto_para=previsto_para,
        criado_por="mnemosine",
    )
    db.add(livre)
    db.commit()
    db.refresh(livre)
    logger.info(
        "mensagem_livre.criada id=%s numero=%s previsto=%s avisos=%s",
        livre.id, num.numero, previsto_para.isoformat(), num.avisos,
    )

    # numero_formatado/avisos nao existem na linha do banco (sao leitura do
    # servidor sobre o que ele entendeu): monta o Out da linha e soma os extras.
    base = MensagemLivreOut.model_validate(livre, from_attributes=True)
    return MensagemLivreCriada(
        **base.model_dump(), numero_formatado=num.formatado, avisos_numero=num.avisos,
    )


@router.get("", response_model=list[MensagemLivreOut])
def listar_mensagens_livres(
    db: Session = Depends(get_db),
    numero: str | None = Query(default=None, description="Filtra por numero (qualquer formato)"),
    estado: str | None = Query(default=None, description="pendente|enviada|falhou|cancelada"),
    limite: int = Query(default=50, ge=1, le=200),
):
    """Lista mensagens livres (pos-voo, historico e conferencia do que esta na fila)."""
    q = select(MensagemLivre)
    if numero:
        try:
            q = q.where(MensagemLivre.numero_destino == normalizar(numero).numero)
        except NumeroInvalido as e:
            raise HTTPException(status_code=422, detail=f"Numero invalido: {e}")
    if estado:
        q = q.where(MensagemLivre.estado == estado)
    linhas = db.scalars(
        q.order_by(MensagemLivre.previsto_para.desc()).limit(limite)
    ).all()
    return list(linhas)


@router.patch("/{livre_id}/cancelar", response_model=MensagemLivreOut)
def cancelar_mensagem_livre(livre_id: uuid.UUID, db: Session = Depends(get_db)):
    """Cancela uma mensagem que ainda nao saiu (so se pendente).

    E o freio de mao desta feature: sem call, nao ha botao de panico por call,
    entao cancelar a linha e o jeito de impedir um envio ja agendado.
    """
    livre = db.scalar(
        select(MensagemLivre).where(MensagemLivre.id == livre_id).with_for_update()
    )
    if not livre:
        raise HTTPException(status_code=404, detail="Mensagem livre nao encontrada")
    if livre.estado != "pendente":
        raise HTTPException(
            status_code=409,
            detail=f"So da pra cancelar mensagem pendente. Essa esta '{livre.estado}'.",
        )
    livre.estado = "cancelada"
    livre.erro_ultimo_envio = "cancelada pelo gestor antes do envio"
    db.commit()
    db.refresh(livre)
    logger.info("mensagem_livre.cancelada id=%s numero=%s", livre.id, livre.numero_destino)
    return livre
