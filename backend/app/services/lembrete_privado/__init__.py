"""Lembretes no PRIVADO do lead (decisoes do gestor de 22/10/2026).

Dois lembretes por call, pelo chip do Nous, com o tom de "esta tudo pronto":
vespera (8h, 10h no fim de semana, so com a call marcada 2 ou mais dias
antes) e dia da call (8h, ou 7h30 com call antes das 10h). Nunca no grupo.

Envio SO pelo ultimo passo do _job_dispatcher, SO com LEMBRETE_PRIVADO_ATIVO
true. LEMBRETE_PRIVADO_MODO_TESTE (padrao true) nao chama o WhatsApp e grava
'simulado'. Freio automatico ao primeiro sinal de restricao, solta so a mao.

Modulos:
    config   envs LEMBRETE_PRIVADO_*
    regra    os horarios da vespera e do dia e os textos (puro)
    servico  ciclo de vida com banco (criar, refazer, cancelar, backfill,
             estado, freio, respostas no privado)
    envio    o passo do dispatcher: portoes 1 a 8, reivindicar e commitar
             antes do WhatsApp, freio, modo teste, vassoura
    grupo    conferir (e corrigir) nome e foto do grupo da call
"""
