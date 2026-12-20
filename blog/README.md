# Blog simples (Flask + SQLite)

Cadastro de usuários, posts em Markdown, página por autor, paginação. Sem comentários, votos ou feed social: é um blog.

## Rodar local
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py            # http://localhost:8080
```

## Docker
```bash
docker build -t meu-blog .
docker run -p 8080:8080 -v blogdata:/data -e COOKIE_SECURE=0 meu-blog
```

## Variáveis de ambiente
| Variável | Padrão | Descrição |
|---|---|---|
| `PORT` | 8080 | Porta HTTP |
| `DATA_DIR` | `/data` (Docker) | Onde ficam `blog.db` e `secret.key` |
| `SECRET_KEY` | gerada e salva em `DATA_DIR` | Assinatura da sessão |
| `COOKIE_SECURE` | 0 | Use `1` em produção com HTTPS |
| `BLOG_NAME` | Meu Blog | Nome exibido |
| `ALLOW_REGISTRATION` | 1 | `0` fecha novos cadastros |

## Deploy no Jelastic (Docker)
1. Publique a imagem num registry (Docker Hub ou GHCR): `docker build -t SEU_USER/meu-blog . && docker push SEU_USER/meu-blog`.
2. No Jelastic: **New Environment → Docker → Custom Containers** e informe a imagem `SEU_USER/meu-blog`.
3. Em **Variables**, defina `COOKIE_SECURE=1`, `SECRET_KEY=<string longa aleatória>` e `BLOG_NAME`.
4. Em **Volumes**, monte um volume em `/data` (senão o SQLite some a cada redeploy).
5. Exponha a porta 8080 (o `EXPOSE` já declara) e use o endpoint SSL do ambiente. Health check: `GET /healthz`.

O container roda como root porque volumes do Jelastic costumam ser montados como root; se sua conta permite, configure um usuário não-root com permissão em `/data`.

## Decisões de arquitetura
- **Monólito server-rendered**: zero build de front, deploy de uma imagem só.
- **SQLite + WAL** em volume: simples e suficiente para blog. Limite: uma instância (sem escala horizontal). Para escalar, troque `db()` por Postgres.
- **Segurança**: senhas com hash (werkzeug), CSRF em todo POST, Markdown sanitizado (nh3), cookies HttpOnly/SameSite, só o autor edita/apaga.
- **Próximos passos**: rate limit no login, RSS, rascunhos, tags, upload de imagens, backup do `/data`.
