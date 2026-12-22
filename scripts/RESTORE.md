# Backup e restauração do banco PostgreSQL

## Como o backup funciona

- **Script:** `scripts/backup_db.sh` (roda `pg_dump --format=custom` dentro do container `carteira-web-postgres-1` e envia o arquivo ao GCS)
- **Agendamento:** crontab do root na VM — `30 3 * * *` (03h30, horário da VM/UTC)
- **Destino:** bucket `gs://carteira-backup-474073` (us-central1, privado), um arquivo por dia: `carteira_YYYYMMDD_HHMM.dump`
- **Retenção:** 90 dias (regra de lifecycle do bucket) + 7 dias de soft delete (arquivo apagado ainda pode ser recuperado por 7 dias)
- **Log:** `~/carteira-web/data/backup.log` na VM
- **Custo:** ~270 MB no bucket → centavos por mês

O botão "Fazer backup agora" da tela de Configurações (Streamlit, legado) e o
endpoint `POST /api/v1/backup` geram um dump extra em `./data/backups/` na VM —
fica só no disco da VM, **não** vai para o GCS. O backup que vale é o do cron.

## Conferir se o backup está rodando

```bash
gcloud storage ls -l gs://carteira-backup-474073 | tail -5
```

O último arquivo deve ser de hoje (ou de ontem, antes das 03h30). Na VM:

```bash
tail -20 ~/carteira-web/data/backup.log
```

## Testar um backup sem mexer em produção (recomendado de tempos em tempos)

Em qualquer máquina com Docker e gcloud (ex.: o notebook local):

```bash
gcloud storage cp gs://carteira-backup-474073/carteira_YYYYMMDD_HHMM.dump /tmp/b.dump
docker run -d --name restore-teste -e POSTGRES_PASSWORD=teste -e POSTGRES_USER=carteira -e POSTGRES_DB=carteira postgres:16-alpine
sleep 5
docker cp /tmp/b.dump restore-teste:/tmp/b.dump
docker exec restore-teste pg_restore -U carteira -d carteira --no-owner --exit-on-error /tmp/b.dump && echo RESTORE_OK
docker exec restore-teste psql -U carteira -d carteira -c "select count(*) from eventos; select count(*) from ativos;"
docker rm -f restore-teste
```

Último teste: 05/11/2026, dump `carteira_20261105_0330.dump` (4,5 MB) —
RESTORE_OK, 30 tabelas, alembic `0017`, 161 eventos / 39 ativos / 26.589
cotações (produção no mesmo dia: 162 / 39 / 26.627 — diferença = lançamentos
feitos depois das 03h30).

## Restaurar em produção (perda ou corrupção de dados)

Rodar na VM (`gcloud compute ssh carteira-clean --zone=us-central1-a --tunnel-through-iap`).

```bash
cd ~/carteira-web

# 1. Baixar o backup desejado
gcloud storage ls gs://carteira-backup-474073 | tail -5
gcloud storage cp gs://carteira-backup-474073/carteira_YYYYMMDD_HHMM.dump /tmp/restore.dump

# 2. Guardar o estado atual antes de sobrescrever (plano B para desfazer)
sudo docker exec carteira-web-postgres-1 sh -c 'pg_dump -U carteira -d carteira --format=custom' > ~/backups/antes_restore_$(date +%Y%m%d_%H%M).dump

# 3. Parar tudo que escreve no banco (o postgres continua no ar)
sudo docker compose stop backend frontend mcp cron nextjs

# 4. Restaurar (--clean apaga e recria cada objeto do dump)
sudo docker cp /tmp/restore.dump carteira-web-postgres-1:/tmp/restore.dump
sudo docker exec carteira-web-postgres-1 pg_restore -U carteira -d carteira --clean --if-exists --no-owner /tmp/restore.dump
sudo docker exec carteira-web-postgres-1 rm /tmp/restore.dump

# 5. Subir de novo e conferir
sudo docker compose up -d
sudo docker compose ps
sudo docker exec carteira-web-postgres-1 psql -U carteira -d carteira -c "select count(*) from eventos; select max(data) from eventos;"
```

Depois: abrir o app, clicar em "Atualizar cotações" e conferir o patrimônio.

## Se a VM inteira for perdida

O banco está no GCS, mas o arquivo `.env` (senhas e chaves) só existe na VM e
no snapshot de disco manual. Numa VM nova: clonar o repo, recriar o `.env`
(o `POSTGRES_PASSWORD` pode ser um novo), `docker compose up -d postgres`,
restaurar o dump (passo 4 acima) e subir o resto.

## Voltar o app para a versão anterior

Cada publicação guarda a versão que estava no ar com a etiqueta `anterior`. Na VM:

```bash
cd ~/carteira-web
sudo docker tag minha-carteira:anterior minha-carteira:latest
sudo docker tag carteira-web-nextjs:anterior carteira-web-nextjs:latest
sudo docker compose up -d --no-build
```

As migrações só acrescentam tabelas e colunas, então a versão anterior funciona
com o banco novo. Só restaure o banco se os **dados** estiverem errados: a
publicação faz um backup logo antes de trocar a versão.
