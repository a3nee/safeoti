# SafeOti

Aplicação desktop para Windows 10/11 que limpa, monitoriza e otimiza o PC. Interface em português de Portugal (e inglês), com tema claro ou escuro.

**Identidade "Monitor Vital":** o SafeOti apresenta-se como o monitor de sinais vitais do PC. Barra lateral e barra de título em grafite com o pulso do PC a lima, fundo de papel milimétrico, "ecrãs" grafite para as leituras em tempo real (painel, destaque da Limpeza, anéis de carga), lima `#c8f23c` como cor de ação e de seleção, títulos em Bahnschrift e números de estado em Cascadia Mono. Grafite e lima mantêm-se iguais nos dois temas.

## Funcionalidades

| Página | O que faz |
| --- | --- |
| **Painel** | CPU (total, por núcleo e frequência), RAM, espaço por unidade, velocidade de leitura/escrita por disco físico, rede em tempo real. Gráficos dos últimos 60 segundos. Temperaturas só aparecem se o sistema as disponibilizar. |
| **Limpeza** | Categorias agrupadas em Sistema (Temp do utilizador e do Windows, miniaturas, relatórios de erros, Windows Update), Browsers (Chrome, Edge, Firefox, Brave, Opera/Opera GX, Vivaldi), Apps e jogos (Discord, Steam, Epic Games Launcher, cache de shaders DirectX/NVIDIA/AMD/Intel) e Reciclagem. Apps que não estão instaladas aparecem como "Não instalado". A página analisa sozinha na primeira visita (as categorias em paralelo) e mostra num cartão de destaque quanto pode libertar, o total já libertado com o SafeOti e a data da última limpeza. Por omissão mantém os ficheiros temporários com menos de 24 horas (podem ser de um instalador a trabalhar). Antes de limpar avisa quais dos browsers/apps escolhidos estão abertos. |
| **Espaço em disco** | Cartões com a ocupação de cada unidade e pastas escolhidas. A análise usa várias threads com partilha de trabalho (cerca de 1,5× a 2× mais rápida) e mostra quatro vistas: **Mapa** (treemap navegável, com caminho e duplo clique para entrar nas pastas), **Pastas** (árvore com % do pai), **Maiores ficheiros** (com data de alteração e filtro por tipo) e **Tipos de ficheiro** (vídeos, imagens, jogos, programas… com as extensões principais). O que se remove vai para a Reciclagem, nunca é apagado de vez sem o aviso do Windows. |
| **Arranque** | Programas que iniciam com o Windows (chaves `Run` de HKCU/HKLM, incluindo WOW6432Node, e pastas de arranque do utilizador e comum). Ativar/desativar usa as chaves `StartupApproved`, como o Gestor de Tarefas: nada é apagado. |
| **Processos** | Nome, PID, CPU %, RAM e utilizador, atualizado a cada 2 s sem perder a seleção nem o scroll. Ordenação por coluna, pesquisa, terminar com confirmação e abrir a pasta do executável. |
| **Modo Gaming** | Guarda o plano de energia atual e muda para Desempenho máximo (se existir) ou Alto desempenho; fecha as apps da lista; opcionalmente dá prioridade Alta ao jogo. Ao desativar repõe o plano e a prioridade. |
| **FPS Máximo** | Perfil persistente de otimizações para jogos: plano Desempenho máximo (criado se estiver oculto), Modo de Jogo ligado, Game DVR e transparências desligados, prioridade do agendador multimédia para jogos, Power Throttling desligado, paragem temporária de serviços (SysMain, WSearch, DiagTrack), HAGS opcional e placa gráfica de alto desempenho por jogo. Mostra o que já está aplicado no PC e repõe os valores anteriores ao desativar. |
| **Otimizações** | Dezoito definições do Windows aplicadas e repostas uma a uma, com um botão **Otimização completa** que aplica de uma vez todas as recomendadas que ainda faltam: atalhos de acessibilidade desligados, Edge fora do segundo plano, destaques da pesquisa, histórico de atividade, relatórios de erros, experiências personalizadas e pedidos de opinião desligados, menus sem atraso, programas de arranque sem espera, animações de janelas desligadas, encerramento mais rápido, sugestões e apps promovidas desligadas, pesquisa sem resultados da web, Widgets desligados, apps da Store paradas em segundo plano, atualizações sem partilha com outros PCs, telemetria no mínimo e ID de publicidade desligado. Mostra o que já está em vigor no PC. |
| **Definições** | Lista de apps a fechar no Modo Gaming, intervalo de atualização do monitor, tema, idioma, animações (podem ser desligadas), iniciar com o Windows. Guardadas em `%APPDATA%\SafeOti\settings.json`. |

### Segurança

- Deteta se está a correr como administrador. Se não estiver, as páginas que precisam mostram um aviso e o botão **Reiniciar como administrador**.
- Botão **Criar ponto de restauro** (PowerShell `Checkpoint-Computer`), com mensagens claras se o Restauro do Sistema estiver desativado ou se já existir um ponto criado nas últimas 24 horas.
- Todas as ações destrutivas pedem confirmação.
- A limpeza só apaga conteúdo das pastas de cada categoria: nunca apaga a própria pasta, não segue nem apaga symlinks, junctions ou outros reparse points e recusa pastas perigosas (raiz da unidade, pasta do utilizador, `C:\Windows`, Program Files…) mesmo que uma variável de ambiente aponte para elas. Ficheiros em uso ou sem permissão são ignorados sem interromper. A Reciclagem é esvaziada com `SHEmptyRecycleBinW`.
- Processos críticos (System, smss.exe, csrss.exe, wininit.exe, winlogon.exe, services.exe, lsass.exe, svchost.exe, entre outros) não podem ser terminados. Terminar o `explorer.exe` mostra um aviso próprio.
- O Modo Gaming só usa `powercfg` e a prioridade de processos: não aplica "tweaks" de registo. Fecha apenas processos do utilizador atual. O estado anterior fica guardado em `%APPDATA%\SafeOti\gaming_state.json` antes de qualquer alteração, por isso pode ser reposto mesmo depois de fechar a app.
- Todas as ações ficam registadas em `%APPDATA%\SafeOti\logs\safeoti.log` (rotativo, 5 × 2 MB).
- Exceções inesperadas ficam no registo e aparecem como mensagem, sem fechar a app.

## Requisitos

- Windows 10 ou 11 (64 bits)
- Python 3.11 ou superior (só para correr a partir do código ou compilar)

## Instalar e correr a partir do código

```bat
cd SafeOti
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Para ter acesso a todas as funções, abra a consola **como administrador** antes de `python main.py`, ou use o botão **Reiniciar como administrador** dentro da app.

`python main.py --minimizado` abre a janela minimizada. É o modo usado ao iniciar com o Windows.

## Compilar o executável

```bat
cd SafeOti
build.bat
```

O `build.bat`:

1. cria o ambiente virtual `.venv` (se não existir);
2. instala as dependências de `requirements.txt`;
3. executa os testes (`build.bat --sem-testes` salta este passo);
4. gera `dist\SafeOti.exe` com PyInstaller: um único ficheiro, sem consola, com o manifesto `SafeOti.manifest` (`requireAdministrator`, DPI por monitor, caminhos longos).

Ao abrir o `.exe`, o Windows pede confirmação de administrador (UAC). Alguns antivírus desconfiam de executáveis PyInstaller não assinados. Se acontecer, assine o executável com um certificado de assinatura de código ou adicione uma exceção.

## Testes

```bat
python -m unittest discover -s tests -v
```

Os testes cobrem a lógica de `core/`: segurança da limpeza (symlinks, raízes proibidas, cancelamento), formato `StartupApproved`, leitura do `powercfg` e validação das definições. Correm em qualquer sistema operativo.

## Estrutura

```
SafeOti/
├── main.py              # ponto de entrada (log, exceções, tema, janela)
├── requirements.txt
├── build.bat            # compila dist\SafeOti.exe
├── SafeOti.manifest   # manifesto do executável (pede administrador)
├── core/                # lógica, sem dependência de PySide6
│   ├── admin.py         # administrador, reinício elevado, ponto de restauro
│   ├── cleaner.py       # análise e limpeza
│   ├── gaming.py        # Modo Gaming (powercfg, apps, prioridade)
│   ├── fps.py           # Perfil FPS Máximo (powercfg, registo, serviços; reversível)
│   ├── tweaks.py        # Otimizações do PC (registo; cada uma reversível)
│   ├── monitor.py       # métricas do sistema
│   ├── processes.py     # lista e término seguro de processos
│   ├── settings.py      # definições JSON e log
│   ├── startup.py       # gestor de arranque e tarefa agendada da própria app
│   └── utils.py         # comandos sem consola, formatação
├── ui/
│   ├── main_window.py   # barra lateral e páginas
│   ├── anim.py          # animações (transição de páginas, menu, barras, sombras)
│   ├── signature.py     # identidade visual: pulso do PC, traço dos títulos, anéis de carga
│   ├── common.py        # diálogos e widgets partilhados
│   ├── widgets.py       # controlo segmentado, cartão de destaque, barras e linhas de duas linhas em tabelas
│   ├── treemap.py       # mapa do espaço (treemap "squarified") da página Espaço em disco
│   ├── icons.py         # ícones de linha (SVG) e logótipo, desenhados em código
│   ├── workers.py       # QThreads (tarefas, monitor, processos)
│   ├── styles.qss       # tema claro "Monitor Vital" (o escuro é obtido em ui/theme.py)
│   ├── check.svg, dash.svg, arrow-up.svg, arrow-down.svg
│   └── pages/           # dashboard, cleaner_page, startup_page, processes_page, gaming_page, settings_page
└── tests/
    └── test_core.py
```

## Notas

- **Iniciar com o Windows:** como o executável pede administrador, o Windows não o arranca a partir da chave `Run`. O SafeOti cria uma tarefa agendada `SafeOti` (ao iniciar sessão, com privilégios mais elevados, 15 s de atraso). Para isso, a app tem de estar a correr como administrador.
- **Cache do Windows Update:** o serviço Windows Update não é parado. Ficheiros em uso por uma atualização em curso são ignorados.
- **Browsers e apps:** feche-os antes de limpar a cache para libertar mais espaço; a Limpeza avisa quais estão abertos.
- **Histórico de limpezas:** o total libertado e a data da última limpeza ficam em `%APPDATA%\SafeOti\cleaner_history.json`.
- **Temperaturas:** o Windows não expõe sensores ao `psutil`. A app tenta a zona térmica ACPI por WMI e esconde a secção se não houver dados.
- **FPS Máximo:** ao contrário do Modo Gaming, altera valores do registo do Windows. Cada valor anterior fica em `%APPDATA%\SafeOti\fps_state.json` e só os valores que o SafeOti mudou são repostos. O ganho de FPS depende do PC e do jogo; algumas otimizações exigem administrador e reiniciar o PC. Não pode ser ativado ao mesmo tempo que o Modo Gaming (ambos mudam o plano de energia).
- **Otimizações:** cada valor anterior fica em `%APPDATA%\SafeOti\tweaks_state.json` e só é reposto o que o SafeOti mudou. Não tocam em nenhum valor usado pelo FPS Máximo, por isso os dois podem estar ativos em simultâneo. Nove exigem administrador; algumas só ficam em vigor depois de terminar sessão ou reiniciar. As que são políticas do Windows fazem as Definições mostrar "gerido pela sua organização" enquanto estiverem aplicadas.
- **Plano "Alto desempenho" oculto:** em alguns portáteis com Modern Standby o plano não está disponível. Nesse caso o Modo Gaming avisa e mantém o plano atual.
