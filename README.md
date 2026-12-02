# Nous

Automação de pré-vendas no WhatsApp. Você cadastra a call do lead e o Nous cuida do caminho até ela: cria o grupo, manda as mensagens na hora certa, lembra o lead no privado e avisa você quando algo precisa de atenção.

> **Atenção.** O Nous manda mensagem de WhatsApp de verdade para os seus leads. Comece sempre no modo simulação, confira os textos e só então ligue o modo real.

## O que ele faz

- **Cadastro de call.** Nome e número do lead, data e hora, funil de origem, closer e link da reunião.
- **Grupo do lead.** Cria o grupo com o lead e o closer, ou adota um grupo que você já criou. Se não conseguir colocar o lead direto, manda o convite no privado.
- **Mensagens programadas (macros).** Cada funil tem a sua sequência. O Nous calcula os horários pela distância até a call e você pode ajustar horário e texto na hora de cadastrar.
- **Lembrete no privado.** Uma mensagem na véspera e outra no dia da call, direto no privado do lead.
- **Remarcação.** Quando o lead não comparece, uma sequência de mensagens tenta remarcar.
- **Funis e macros editáveis.** Tudo na tela de Macros: criar funil, escrever o convite e montar as mensagens.
- **Proteção do chip.** Ritmo de envio limitado e teto de grupos por dia, para não queimar o número.
- **Agente de respostas (opcional, vem desligado).** Responde o lead sozinho para confirmar presença, com inteligência artificial.

## O que você precisa

- Um computador ou servidor com **Docker** instalado (Docker Desktop no Mac ou Windows, Docker Engine no Linux).
- Um **número de WhatsApp dedicado** para o Nous. Não use o seu número pessoal.
- Uns 2 GB de memória livres.

## Instalação

1. Baixe o projeto e entre na pasta.

```bash
git clone <endereço deste repositório> nous
```

```bash
cd nous
```

2. Crie a configuração. Este comando cria o arquivo `.env` e sorteia todas as senhas. Ele mostra na tela o **usuário e a senha do painel**: guarde.

```bash
./preparar.sh
```

3. Suba o sistema. Na primeira vez demora alguns minutos.

```bash
docker compose up -d --build
```

4. Abra o painel em **http://localhost:8080** e entre com o usuário e a senha do passo 2.

Pronto. O sistema nasce em **modo simulação** (uma faixa preta no topo avisa): você pode cadastrar calls e ver tudo funcionando sem que nenhuma mensagem real saia.

## Primeiros passos no painel

1. **Macros.** Cada funil já vem com um convite e 8 mensagens de exemplo. Troque pelos seus textos. Onde aparecer `[insira aqui o link ...]`, cole o seu link.
2. **Closer.** Na tela de nova call, cadastre o closer (nome e WhatsApp).
3. **Nova call.** Cadastre uma call de teste e veja as mensagens programadas na tela da call.

### Campos automáticos

Nas macros: `{nome_lead}` `{data_call}` `{hora_call}` `{contexto}` `{funil}` `{link_call}`.

No convite: `{nome}` `{nome_completo}` `{data_call}` `{hora_call}` `{link_convite}` `{funil}` `{contexto}`.

Nos lembretes do privado: `{nome}` `{hora}`.

Macro que usa `{link_call}` exige que a call tenha link cadastrado. Sem link, o Nous não deixa cadastrar, para nunca mandar mensagem com link em branco.

## Ligando o WhatsApp de verdade

Faça isto só depois de conferir todos os textos no modo simulação.

1. Abra o arquivo `.env` e deixe a linha do modo simulação vazia:

```text
EVOLUTION_MOCK=
```

2. Reinicie para valer a mudança.

```bash
docker compose up -d
```

3. Prepare a conexão (cria a conexão e liga o retorno das mensagens). Roda uma vez.

```bash
docker compose exec backend python scripts/setup_chip_principal.py
```

4. No painel, abra **Conexão**, gere o QR code e leia com o WhatsApp do número dedicado (Aparelhos conectados, Conectar aparelho).

5. Para os lembretes no privado saírem de verdade, troque no `.env` e reinicie:

```text
LEMBRETE_PRIVADO_MODO_TESTE=false
```

### Cuidados com o chip

- Use um número com algum tempo de uso. Número novo que sai criando grupo e mandando mensagem é bloqueado rápido.
- Comece devagar: poucas calls por dia na primeira semana.
- Não aumente `GRUPOS_CRIADOS_MAX_DIA` nem `CHIP_MAX_MSG_POR_MIN` sem necessidade.
- Se o chip cair, o Nous para de enviar e guarda as mensagens. Ele não finge que enviou.

## Avisos para você

Coloque o seu número em `ALERT_WHATSAPP_NUMBER` (só dígitos, com 55 e DDD) e reinicie. O Nous passa a avisar no seu WhatsApp quando o chip cai, uma mensagem falha ou um lead não entra no grupo.

### Chip de avisos (opcional)

Se o aviso sair pelo mesmo chip que caiu, ele não chega. Para resolver, pareie um segundo número só para avisos:

```bash
docker compose exec backend python scripts/setup_chip_alerta.py --qr
```

## Agente de respostas (opcional)

Vem desligado. Ligado, ele responde o lead em seu nome para confirmar presença, e passa para você tudo que for objeção, preço, pedido de falar com uma pessoa, áudio ou imagem.

Para ligar: crie uma chave em console.anthropic.com, preencha `ANTHROPIC_API_KEY` e `AGENTE_NOME` (o nome com que ele se apresenta) no `.env`, troque `AGENTE_AUTOPILOT_ATIVO=true` e reinicie. O uso da chave é cobrado pela Anthropic. O roteiro do agente fica em `backend/app/services/agente/playbook.md`.

## Segurança

- O painel só abre com senha. Sem `PAINEL_SENHA` ele fica bloqueado.
- Só o painel fica acessível, e só neste computador (`127.0.0.1`). Banco, API e Evolution conversam apenas pela rede interna do Docker.
- Para acessar pela internet, coloque um domínio com HTTPS na frente da porta do painel (Caddy, Nginx ou Cloudflare Tunnel). Não abra a porta direto sem HTTPS: a senha trafegaria aberta.
- O arquivo `.env` guarda todas as senhas. Nunca compartilhe nem suba para o GitHub (o `.gitignore` já barra).

## Dia a dia

Ver o que está acontecendo:

```bash
docker compose logs -f backend
```

Parar tudo (os dados ficam guardados):

```bash
docker compose down
```

Atualizar para uma versão nova:

```bash
git pull
```

```bash
docker compose up -d --build
```

Cópia de segurança do banco:

```bash
docker compose exec postgres pg_dump -U nous nous > backup-nous.sql
```

## Para quem vai mexer no código

- **Backend:** Python, FastAPI, SQLAlchemy, PostgreSQL 16, Alembic (migrations manuais em `backend/alembic/versions/`), APScheduler.
- **Frontend:** React 18, Vite, TypeScript, Tailwind.
- **WhatsApp:** Evolution API v2.

Ambiente de desenvolvimento (API com recarga automática na porta 8000):

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d
```

```bash
cd frontend && npm install && npm run dev
```

Testes do backend (precisam de um PostgreSQL descartável para a parte que usa banco):

```bash
cd backend && pip install -r requirements.txt -r requirements-dev.txt && python -m pytest -q
```

Regras da casa:

- Mudança de banco é sempre migration versionada, nunca alteração direta.
- A regra de uma call (validação e horários) mora em `backend/app/services/call_plan.py`. Criar e editar usam as mesmas funções.
- O cliente do WhatsApp nunca levanta exceção: toda falha volta como resultado com o campo `erro`.
- Nenhuma falha é silenciosa: erro vira log e, se afetar um lead, vira aviso.

## Aviso

Este projeto é entregue como está, para teste. Quem instala é responsável pelo uso do número de WhatsApp, pelo conteúdo das mensagens e por respeitar as regras do WhatsApp e a legislação de proteção de dados.
