#!/bin/sh
# Cria o .env a partir do .env.example e sorteia as senhas. Rode uma vez.
set -e
cd "$(dirname "$0")"
if [ -f .env ]; then
  echo "Ja existe um arquivo .env aqui. Nao mexi em nada."
  exit 0
fi
sorteia() { LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom | head -c "$1"; }
cp .env.example .env
SENHA_PAINEL=$(sorteia 16)
troca() { # troca "CHAVE=" por "CHAVE=valor" (so a primeira linha exata)
  awk -v k="$1" -v v="$2" 'BEGIN{f=0} { if (!f && $0 == k"=") { print k"="v; f=1 } else print }' .env > .env.tmp && mv .env.tmp .env
}
troca POSTGRES_PASSWORD "$(sorteia 32)"
troca EVO_POSTGRES_PASSWORD "$(sorteia 32)"
troca EVOLUTION_API_KEY "$(sorteia 40)"
troca WEBHOOK_SECRET "$(sorteia 40)"
troca PAINEL_SENHA "$SENHA_PAINEL"
chmod 600 .env
echo "Pronto. Arquivo .env criado com senhas sorteadas."
echo ""
echo "Login do painel:"
echo "  usuario: nous"
echo "  senha:   $SENHA_PAINEL"
echo ""
echo "Guarde essa senha (ela tambem esta no arquivo .env, em PAINEL_SENHA)."
echo "Proximo passo: docker compose up -d --build"
