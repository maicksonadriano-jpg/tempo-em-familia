# Como publicar o Tempo em Família

Existem três caminhos de distribuição, do mais rápido ao mais amplo:

| Caminho | Onde aparece | Esforço |
|---|---|---|
| **GitHub Releases** | Página de downloads do projeto (`.deb` para baixar) | Automático a cada versão |
| **PPA no Launchpad** | Gerenciador de Aplicativos do Mint e Ubuntu, depois que o usuário adiciona o PPA | Configuração única e um comando por versão |
| **Repositório oficial do Debian/Ubuntu** | Gerenciador de Aplicativos de todo mundo, sem precisar adicionar nada | Processo de revisão longo (meses), com um patrocinador do Debian |

> O **Flathub** não serve para este app: ele precisa de um serviço do sistema (root) e de uma
> regra de login (PAM), e um Flatpak roda isolado do sistema.

## 1. GitHub

1. Crie uma conta em <https://github.com/signup>.
2. Crie um repositório **público** e **vazio** chamado `tempo-em-familia` (sem README e sem licença,
   porque eles já estão aqui).
3. Na pasta do projeto:

   ```bash
   git remote add origin https://github.com/maicksonadriano-jpg/tempo-em-familia.git
   git push -u origin main
   ```

   O Git pede usuário e senha. No lugar da senha, use um **token de acesso**: GitHub → Settings →
   Developer settings → Personal access tokens → *Generate new token (classic)*, com o escopo `repo`
   e `workflow`. Outra opção é instalar o `gh` (`sudo apt install gh`) e rodar `gh auth login`.

4. Para publicar uma versão, crie uma tag:

   ```bash
   git tag v1.0.0
   git push origin v1.0.0
   ```

   A automação (`.github/workflows/release.yml`) roda os testes, gera o `.deb` e cria a página da
   versão com o arquivo para download.

## 2. PPA (loja do Mint/Ubuntu)

### Configuração única

1. Crie uma conta em <https://launchpad.net>.
2. Crie uma chave GPG e envie para o servidor do Ubuntu:

   ```bash
   gpg --full-generate-key                 # RSA 4096, com o mesmo e-mail da conta Launchpad
   gpg --list-keys                         # copie a impressão digital (40 caracteres)
   gpg --keyserver keyserver.ubuntu.com --send-keys IMPRESSAO_DIGITAL
   ```

   No Launchpad: *seu perfil → OpenPGP keys → Import* e cole a impressão digital. Confirme o e-mail
   cifrado que chega.
3. No Launchpad: *seu perfil → Create a new PPA*, com o nome `tempo-em-familia`.
4. Instale as ferramentas:

   ```bash
   sudo apt install devscripts debhelper dput
   ```

5. Coloque o **seu nome e e-mail** (os mesmos da chave GPG) em `debian/control` (campo `Maintainer`)
   e na última linha de `debian/changelog`.

### A cada versão

```bash
dch -v 1.0.1 -D noble "Descrição da mudança"   # nova entrada no changelog
debuild -S -sa                                  # gera e assina o pacote-fonte
dput ppa:maicksonadriano-jpg/tempo-em-familia ../tempo-em-familia_1.0.1_source.changes
```

O Launchpad compila o pacote em cerca de 15 minutos. Para atender também o **Linux Mint 21**
(base Ubuntu 22.04 *jammy*), use *View package details → Copy packages* no PPA e copie o
pacote de `noble` para `jammy`. Como o pacote é `all` (Python), não precisa compilar de novo.

Versões do Mint e suas bases Ubuntu: Mint 22.x → `noble` (24.04), Mint 21.x → `jammy` (22.04).

### Como o usuário instala

```bash
sudo add-apt-repository ppa:maicksonadriano-jpg/tempo-em-familia
sudo apt update
```

Depois disso, o app aparece na busca do Gerenciador de Aplicativos e é atualizado pelo
Gerenciador de Atualizações.

## 3. Repositório oficial (opcional, longo prazo)

1. Abra um pedido "ITP" (*Intent To Package*) no sistema de bugs do Debian.
2. Envie o pacote para <https://mentors.debian.net> e peça um patrocinador (*RFS*).
3. Depois de aceito no Debian, o pacote chega ao Ubuntu e ao Linux Mint nas versões seguintes.
