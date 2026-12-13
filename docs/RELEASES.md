# Publicar uma versão do SafeOti

As atualizações chegam aos utilizadores através das **GitHub Releases** de
`a3nee/safeoti`. O SafeOti consulta
`https://api.github.com/repos/a3nee/safeoti/releases/latest` (ver `core/updater.py`).

## Publicar (automático, recomendado)

1. Altere `__version__` em `core/__init__.py` (por exemplo `"1.3.0"`).
2. (Opcional) Escreva as novidades em `docs/release-notes/v1.3.0.md`. Se o ficheiro
   não existir, o GitHub gera as notas a partir dos commits.
3. Faça commit e envie a etiqueta:

   ```powershell
   git commit -am "SafeOti 1.3.0"
   git tag v1.3.0
   git push origin main v1.3.0
   ```

O workflow `.github/workflows/release.yml` corre no Windows: confirma que a
etiqueta corresponde a `__version__`, corre os testes, compila `SafeOti.exe` e
`SafeOti-Setup.exe`, gera os `.sha256` e cria a versão com os quatro ficheiros.
Acompanhe em *Actions* no GitHub. Em poucas horas (ou ao abrirem a app) os
utilizadores recebem a atualização.

- Etiquetas com sufixo (`v1.3.0-beta`) são publicadas como *pre-release* e **não**
  são oferecidas aos utilizadores — servem para testar.
- Se a etiqueta não corresponder à versão no código, o workflow falha e nada é publicado.
- Em CI os executáveis não são assinados (o certificado de teste só existe no seu PC).

## Publicar à mão (alternativa)

```bat
build_installer.bat
```

```powershell
foreach ($n in "SafeOti-Setup.exe","SafeOti.exe") {
  $h = (Get-FileHash dist\$n -Algorithm SHA256).Hash.ToLower()
  "$h  $n" | Set-Content -Encoding ascii dist\$n.sha256
}
```

Depois crie a versão em *Releases → Draft a new release* com a etiqueta `v1.3.0`
e anexe `SafeOti-Setup.exe` e `SafeOti-Setup.exe.sha256` (e, se quiser, a versão
portátil `SafeOti.exe` + `.sha256`). Não a deixe como *draft* nem *pre-release*.

## Comportamento na aplicação

- **Verificação:** ao abrir (4 s depois) e a cada 6 horas, se "Procurar
  atualizações" estiver ativo nas Definições.
- **Atualização automática** (Definições → "Transferir e instalar atualizações
  automaticamente", ativa por omissão; só no `.exe` compilado): a nova versão é
  transferida em segundo plano e verificada (tamanho + SHA-256). Fica pronta e é
  instalada quando o SafeOti fecha; o botão "Reiniciar e atualizar" na barra
  lateral instala já e volta a abrir a app.
- **Sem atualização automática:** aparece a janela "Atualização disponível" com as
  notas, "Transferir e instalar", "Ignorar esta versão" e "Mais tarde".
- **Botão "Procurar atualizações"** (barra lateral e Definições): mostra sempre o
  resultado. Muda de estado: "Atualizar para X", "A transferir X… N%",
  "Reiniciar e atualizar".
- **Instalação:** o SafeOti abre `SafeOti-Setup.exe --update` (sem assistente). O
  instalador espera que o SafeOti feche, instala na mesma pasta mantendo os
  atalhos e volta a abri-lo (`--no-launch` quando a instalação acontece ao fechar).
- As transferências só são aceites por HTTPS a partir de `github.com` /
  `*.githubusercontent.com`; um SHA-256 que não corresponda apaga o ficheiro.
