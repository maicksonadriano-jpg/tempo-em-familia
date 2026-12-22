<p align="center"><img src="data/tempo-em-familia.svg" width="96" alt=""></p>

<h1 align="center">Tempo em Família</h1>

<p align="center">Controle dos pais para Linux Mint e Ubuntu: horários, limites de tempo,
bloqueio de aplicativos e relatórios de uso.</p>

![Painel de uso do mês](docs/screenshots/painel-mes.png)

<sub>Screenshots com dados de demonstração (simulados).</sub>

## Recursos

| Recurso | Como funciona |
|---|---|
| **Dias e horários permitidos** | Grade semanal em blocos de 30 min. Fora do horário, o **login é negado** e uma sessão aberta é **encerrada** depois de avisos. |
| **Limite diário de tempo de tela** | Minutos por dia da semana (ex.: 2 h nos dias úteis, 3 h no fim de semana). Só conta o tempo com a tela desbloqueada e em uso: mais de 5 min parado não conta. |
| **Bloquear aplicativos** | O app é fechado assim que abre e a criança recebe uma notificação. |
| **Limite de tempo por aplicativo** | Minutos por dia, para cada dia da semana. Quando o tempo acaba, o app é fechado até o dia seguinte. |
| **Avisos e tempo extra** | Notificações aos 15, 5 e 1 min do fim, mais 60 s para salvar o trabalho. Botões +15/+30/+60 min valem só para o dia. |
| **Relatórios** | Tempo total, média diária e dia de pico. Gráficos **por hora**, **por dia** (semana e mês, com a linha do limite) e ranking **por aplicativo**. |
| **Atividade** | Histórico de logins negados, sessões encerradas, apps fechados e avisos. |
| **Contas novas** | Toda conta comum (sem privilégios de administrador) criada no computador passa a ser supervisionada automaticamente. Dá para desligar no painel. |

| Horários e limites | Aplicativos |
|---|---|
| ![](docs/screenshots/horarios.png) | ![](docs/screenshots/aplicativos.png) |

## Instalação

**Pela página de versões (GitHub Releases):** baixe o arquivo `tempo-em-familia_*_all.deb`
da versão mais recente e dê dois cliques nele. Ou, no terminal:

```bash
sudo apt install ./tempo-em-familia_1.0.0_all.deb
```

**Pela loja (Gerenciador de Aplicativos), via PPA:**

```bash
sudo add-apt-repository ppa:maicksonadriano-jpg/tempo-em-familia
sudo apt update
```

Depois disso, o **Tempo em Família** aparece na busca do Gerenciador de Aplicativos e recebe
atualizações junto com o sistema.

**A partir do código-fonte:**

```bash
make deb
sudo apt install ./dist/tempo-em-familia_*_all.deb
```

## Primeiros passos

1. Abra **Tempo em Família** no menu. Contas que já são administradoras do computador (grupo
   `sudo`) têm acesso direto. Outras contas veem o botão *Tornar-me administrador*, que pede a
   senha de administrador.
2. Clique em **+** e escolha a conta da criança. Ela recebe regras padrão: 07h–21h, 2 h por dia
   (3 h no fim de semana).
3. Ajuste os **Horários e limites** e os **Aplicativos**, depois clique em **Salvar alterações**.
   As regras valem na hora.

A conta da criança deve ser uma **conta comum**, sem privilégios de administrador. Uma conta
administradora poderia desligar o controle, por isso o app não deixa supervisioná-la. A criança
também não pode saber a senha de nenhum administrador.

Para conhecer o painel sem mexer no sistema: `tempo-em-familia --demo` (dados simulados).

## Como funciona

```
tempo-em-familia-daemon (root, systemd)   a cada 5 s:
  ├─ logind  → sessões da criança (ativa? bloqueada?)
  ├─ X11     → janela em foco (_NET_ACTIVE_WINDOW / WM_CLASS) e ociosidade (XScreenSaver)
  ├─ /proc   → processos da criança → aplicativo (.desktop, Flatpak, Snap)
  ├─ grava o uso em /var/lib/tempo-em-familia/usage.db (SQLite, blocos de 1 h)
  └─ aplica as regras: avisos, encerramento de sessão, fechamento de apps
pam-check (pam_exec)                      nega o login fora do horário ou sem tempo restante
tempo-em-familia (GTK)                    painel: lê o banco e edita /etc/tempo-em-familia/config.json
```

- A regra de login vale **somente** para membros do grupo `tempofamilia-criancas`.
- Configuração e histórico pertencem a `root:tempofamilia-admin`: a criança não consegue ler nem alterar.
- Logs: `journalctl -u tempo-em-familia -f`

## Limitações

- **Filtro de sites** não está incluído. Combine com um DNS familiar (ex.: CleanBrowsing ou
  OpenDNS FamilyShield) nas configurações de rede.
- Em sessões **Wayland** não dá para saber qual janela está em foco: o tempo por app passa a ser
  "app aberto" em vez de "app em uso". O Linux Mint usa X11 por padrão.
- Um programa **copiado e renomeado** pode escapar da identificação. Nesses casos, use o campo
  "Nomes adicionais" da regra do aplicativo.
- No modo **Bloquear tela**, a criança pode desbloquear com a própria senha, e o serviço bloqueia
  de novo em seguida. O modo padrão, **Encerrar sessão**, é mais rígido.

## Desinstalar

```bash
sudo apt remove tempo-em-familia      # mantém regras e histórico
sudo apt purge tempo-em-familia       # apaga tudo
```

## Desenvolvimento

```bash
make test        # testes
make validate    # valida a ficha da loja (AppStream) e os atalhos
make deb         # gera dist/tempo-em-familia_<versão>_all.deb
./bin/tempo-em-familia --demo
```

Para publicar uma nova versão no GitHub e na loja, veja [docs/PUBLICAR.md](docs/PUBLICAR.md).

## Licença

[GPL-3.0-or-later](LICENSE).
