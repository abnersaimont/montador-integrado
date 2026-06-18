#target "indesign"
(function () {
  // ==========================
  // Utilidades básicas / JSON
  // ==========================
  if (typeof JSON === "undefined") { JSON = {}; }
  JSON.parse = JSON.parse || function (sJSON) { return eval('(' + sJSON + ')'); };

  function alertErr(msg, e) {
    alert(msg + (e && e.message ? ("\n\n" + e.message) : ""));
  }

  function openJsonFileDialog() {
    var f = File.openDialog("Selecione o JSON gerado pelo app Python", "Arquivos JSON:*.json");
    return f || null;
  }

  function readFileText(f) {
    f.encoding = "UTF-8";
    if (!f.open("r")) throw new Error("Não foi possível abrir o arquivo JSON.");
    var s = f.read();
    f.close();
    return s;
  }

  function hasValue(v) {
    return v != null && String(v).replace(/\s+/g, "").length > 0;
  }

  function limpaAlt(x){
    return String(x || "").replace(/^[A-E](?:[\.\-\)]|\s)\s*/i, "");
  }

  function qcon_isCertoErrado(q) {
    try {
      var modalidade = String((q && q.Modalidade) || "").toLowerCase();
      if (modalidade === "certo ou errado") return true;
      var gabarito = String((q && q.Gabarito) || "").toUpperCase();
      if (gabarito === "CERTO" || gabarito === "ERRADO") return true;
      var a = String((q && q.AlternativaA) || "").toLowerCase();
      var b = String((q && q.AlternativaB) || "").toLowerCase();
      var c = String((q && q.AlternativaC) || "").replace(/\s+/g, "");
      var d = String((q && q.AlternativaD) || "").replace(/\s+/g, "");
      var e = String((q && q.AlternativaE) || "").replace(/\s+/g, "");
      return a === "certo" && b === "errado" && !c && !d && !e;
    } catch(_) {}
    return false;
  }

  function resolveQuestionFile(pathStr, jsonPath) {
    if (!pathStr) return null;
    try {
      var f0 = File(pathStr);
      if (f0.exists) return f0;
      var fLegacy = qcon_tryLegacyMediaRewrite(pathStr);
      if (fLegacy && fLegacy.exists) return fLegacy;
      if (jsonPath) {
        var pJSON = File(jsonPath).parent;
        var f1 = File(pJSON.fsName + "/" + pathStr);
        if (f1.exists) return f1;
      }
    } catch(_){}
    return null;
  }

  function qcon_tryLegacyMediaRewrite(pathStr) {
    if (!pathStr) return null;
    try {
      var raw = String(pathStr).replace(/\\/g, "/");
      var rawLower = raw.toLowerCase();
      var marker = "/montador-apostila/banco-questoes/";
      var idx = rawLower.indexOf(marker);
      if (idx === -1) return null;
      var suffix = raw.substring(idx + marker.length);
      var rewritten = "C:/Users/Abner/Documents/VS Code/Dados Montador Integrado/banco-questoes/" + suffix;
      var f = File(rewritten);
      if (f.exists) return f;
    } catch(_){}
    return null;
  }

  function ensureStoryFlow(docRef, firstFrameRef, gb, inset) {
    try { firstFrameRef.parentStory.recompose(); } catch(_) {}
    var tail = firstFrameRef;
    while (tail.overflows) {
      var newPage  = docRef.pages.add(LocationOptions.AT_END);
      var newFrame = newPage.textFrames.add();
      newFrame.geometricBounds = gb.slice(0);
      try { newFrame.textFramePreferences.insetSpacing = inset.slice ? inset.slice(0) : inset; } catch(_){}
      try { tail.nextTextFrame = newFrame; } catch(_){}
      tail = newFrame;
      try { firstFrameRef.parentStory.recompose(); } catch(_) {}
    }
  }

  function appendParagraph(story, text) {
    story.insertionPoints[-1].contents = String(text || "") + "\r";
  }

  function storyHasSearchableText(story) {
    if (!story || !story.isValid) return false;
    try {
      if (!story.texts || story.texts.length === 0) return false;
      var contents = story.contents;
      return contents != null;
    } catch(_) {
      return false;
    }
  }

  function findMarkerRange(story, marker) {
    if (!storyHasSearchableText(story) || !marker) return null;
    app.findTextPreferences = NothingEnum.nothing;
    app.changeTextPreferences = NothingEnum.nothing;
    app.findTextPreferences.findWhat = String(marker || "");
    var hits = [];
    try { hits = story.findText(); } catch(_) { hits = []; }
    app.findTextPreferences = NothingEnum.nothing;
    app.changeTextPreferences = NothingEnum.nothing;
    return (hits && hits.length) ? hits[hits.length - 1] : null;
  }

  function appendQuestionBlock(docRef, frameRef, gb, inset, questions, beforeMarker) {
    var story = frameRef.parentStory;
    var insertAt = story.insertionPoints[-1];
    if (beforeMarker) {
      try {
        var markerRange = findMarkerRange(story, beforeMarker);
        if (markerRange) insertAt = markerRange.insertionPoints[0];
      } catch(_){}
    }
    insertAt.contents = "\r";

    for (var i = 0; i < questions.length; i++) {
      var q = questions[i] || {};
      var banca = q.Banca || "";
      var ano = q.Ano || "";
      insertAt.contents = (i + 1) + ". " + banca + (ano ? " - " + ano : "") + "\r";
      if (hasValue(q.TextoAssociado)) insertAt.contents = String(q.TextoAssociado) + "\r";
      if (hasValue(q.Enunciado)) insertAt.contents = String(q.Enunciado) + "\r";

      var alts = qcon_isCertoErrado(q)
        ? [["", "CERTO"], ["", "ERRADO"]]
        : [
            ["A", limpaAlt(q.AlternativaA)],
            ["B", limpaAlt(q.AlternativaB)],
            ["C", limpaAlt(q.AlternativaC)],
            ["D", limpaAlt(q.AlternativaD)],
            ["E", limpaAlt(q.AlternativaE)]
          ];
      for (var a = 0; a < alts.length; a++) {
        if (hasValue(alts[a][1])) insertAt.contents = (alts[a][0] ? "(" + alts[a][0] + ") " : "(   ) ") + alts[a][1] + "\r";
      }

      var imgPaths = [];
      try {
        if (q.Imagens && q.Imagens.length) imgPaths = q.Imagens.slice(0);
      } catch(_){}
      for (var m = 0; m < imgPaths.length; m++) {
        try {
          var imgFile = resolveQuestionFile(imgPaths[m], null);
          if (imgFile && imgFile.exists) {
            var rect = story.insertionPoints[-1].rectangles.add();
            rect.strokeWeight = 0;
            rect.contentType = ContentType.GRAPHIC_TYPE;
            rect.anchoredObjectSettings.anchoredPosition = AnchorPosition.INLINE_POSITION;
            rect.place(imgFile);
            try { rect.fit(FitOptions.FRAME_TO_CONTENT); } catch(_){}
            try {
              if (rect.graphics && rect.graphics.length > 0 && rect.graphics[0].itemLink) {
                rect.graphics[0].itemLink.unlink();
              }
            } catch(_){}
            story.insertionPoints[-1].contents = "\r";
          }
        } catch(_){}
      }

      insertAt.contents = "\r";
      ensureStoryFlow(docRef, frameRef, gb, inset);
    }
  }

  function appendAnswerKey(docRef, frameRef, gb, inset, answers, afterMarker) {
    var story = frameRef.parentStory;
    var insertAt = story.insertionPoints[-1];
    if (afterMarker) {
      try {
        var markerRange = findMarkerRange(story, afterMarker);
        if (markerRange) insertAt = markerRange.insertionPoints[-1];
      } catch(_){}
    }
    insertAt.contents = "\r";
    ensureStoryFlow(docRef, frameRef, gb, inset);

    var tabela = insertAt.tables.add({ columnCount: 2, bodyRowCount: answers.length });
    for (var r = 0; r < answers.length; r++) {
      tabela.rows[r].cells[0].contents = String(r + 1);
      tabela.rows[r].cells[1].contents = String(answers[r] || "");
      try {
        tabela.rows[r].cells[0].texts[0].justification = Justification.CENTER_ALIGN;
        tabela.rows[r].cells[1].texts[0].justification = Justification.CENTER_ALIGN;
      } catch(_){}
    }
    try {
      tabela.columns[0].width = "22mm";
      tabela.columns[1].width = "22mm";
    } catch(_){}
    ensureStoryFlow(docRef, frameRef, gb, inset);
  }

  function appendQuestionsToDoc(docRef, quadroLabel, questions, jsonPath) {
    if (!docRef || !docRef.isValid || !questions || !questions.length) return;

    var anchorFrame = null;
    for (var p = 0; p < docRef.pages.length; p++) {
      var frames = docRef.pages[p].textFrames;
      for (var f = 0; f < frames.length; f++) {
        if (frames[f].label === quadroLabel) {
          anchorFrame = frames[f];
          break;
        }
      }
      if (anchorFrame) break;
    }
    if (!anchorFrame) throw new Error("Quadro de destino não encontrado para inserir questões.");

    var gb = anchorFrame.geometricBounds.slice(0);
    var inset = anchorFrame.textFramePreferences.insetSpacing.slice ? anchorFrame.textFramePreferences.insetSpacing.slice(0) : anchorFrame.textFramePreferences.insetSpacing;

    var tail = anchorFrame;
    try {
      while (tail.nextTextFrame && tail.nextTextFrame.isValid) tail = tail.nextTextFrame;
    } catch(_){}

    appendQuestionBlock(docRef, tail, gb, inset, questions, "GABARITO");

    var answers = [];
    for (var i = 0; i < questions.length; i++) answers.push(String((questions[i] || {}).Gabarito || "").toUpperCase());
    appendAnswerKey(docRef, tail, gb, inset, answers, "GABARITO");
  }

  function qcon_pageHasAnyItems(pageRef) {
    try {
      return !!(pageRef && pageRef.isValid && pageRef.pageItems && pageRef.pageItems.length > 0);
    } catch(_) {}
    return false;
  }

  function qcon_getAppendPage(docRef) {
    if (!docRef || !docRef.isValid) throw new Error("Documento de destino inválido.");
    if (docRef.pages.length === 0) return docRef.pages.add();
    if (docRef.pages.length === 1 && !qcon_pageHasAnyItems(docRef.pages[0])) return docRef.pages[0];
    return docRef.pages.add(LocationOptions.AT_END);
  }

  function qcon_copyPageItemsFallback(srcPage, targetDoc) {
    var targetPage = qcon_getAppendPage(targetDoc);
    var items = [];
    try { items = srcPage.pageItems.everyItem().getElements(); } catch(_) { items = []; }
    for (var i = 0; i < items.length; i++) {
      try { items[i].duplicate(targetPage); } catch(_){}
    }
    return targetPage;
  }

  function qcon_duplicatePageIntoDoc(srcPage, targetDoc) {
    try {
      if (targetDoc.pages.length === 0) targetDoc.pages.add();
      srcPage.duplicate(LocationOptions.AT_END, targetDoc.pages[-1]);
      return true;
    } catch(_) {}
    qcon_copyPageItemsFallback(srcPage, targetDoc);
    return false;
  }

  // ==========================
  // REMOVER HYPERLINKS / DESTINOS
  // ==========================
  function removerHyperlinksEDestinos(doc){
    if (!doc || !doc.isValid) return;

    try {
      if (doc.hyperlinks && doc.hyperlinks.length){
        for (var i = doc.hyperlinks.length - 1; i >= 0; i--){
          try { doc.hyperlinks[i].remove(); } catch(e){}
        }
      }

      if (doc.hyperlinkTextDestinations && doc.hyperlinkTextDestinations.length){
        for (var j = doc.hyperlinkTextDestinations.length - 1; j >= 0; j--){
          try { doc.hyperlinkTextDestinations[j].remove(); } catch(e){}
        }
      }

      if (doc.hyperlinkPageDestinations && doc.hyperlinkPageDestinations.length){
        for (var k = doc.hyperlinkPageDestinations.length - 1; k >= 0; k--){
          try { doc.hyperlinkPageDestinations[k].remove(); } catch(e){}
        }
      }

      if (doc.hyperlinkURLDestinations && doc.hyperlinkURLDestinations.length){
        for (var m = doc.hyperlinkURLDestinations.length - 1; m >= 0; m--){
          try { doc.hyperlinkURLDestinations[m].remove(); } catch(e){}
        }
      }
    } catch (eTop) {
      // silencioso de propósito
    }
  }

  // ==========================
  // Texto / Parágrafos
  // ==========================
  function normalizarQuebras(txt){
    if (!txt) return txt;
    txt = txt.replace(/\r\n/g, "\n").replace(/\n/g, "\r");
    txt = txt.replace(/(\r\s*){2,}/g, "\r");
    return txt;
  }

  function dividirParagrafosSemVazios(txt){
    var partes = txt.split("\r"), out = [];
    for (var i=0;i<partes.length;i++) if (partes[i] !== "") out.push(partes[i]);
    return out;
  }

  // ==========================
  // Substituição nas CAIXINHAS (por ObjectStyle)
  // - percorre doc.allPageItems
  // - filtra TextFrames por ObjectStyle "CAIXINHA SL" / "CAIXINHA OP"
  // - substitui tabulações UMA A UMA via characters[pos]
  // ==========================
  // Alteração mínima: agora aceita startIndex para continuar a sequência
  // e retorna nextIndex para o chamador manter o índice global.
  function substituirTabsPorParagrafosNasCaixinhas(doc, paragrafos, startIndex){
    if (!doc || !doc.isValid) return {
      usados: 0,
      sobraram: (paragrafos ? paragrafos.length : 0),
      nextIndex: (startIndex || 0)
    };
    if (!paragrafos || !paragrafos.length) return {usados:0, sobraram:0, nextIndex:(startIndex || 0)};

    var estilosAlvo = ["CAIXINHA SL", "CAIXINHA OP"];
    var todasAsCaixas = doc.allPageItems;
    var indiceParagrafo = (typeof startIndex === "number" ? startIndex : 0);
    var contadorSubstituicao = 0;

    // Pequena função auxiliar: substitui tabs dentro de um TextFrame específico
    function substituirNoFrame(tf){
      if (!tf || !tf.isValid) return;

      // Garante acesso ao texto do quadro (story do próprio quadro)
      if (!tf.texts || tf.texts.length === 0) return;

      var textoDoQuadro = tf.texts[0];

      // 1) Caminho principal: procura por "\t" e troca via characters[pos]
      while (indiceParagrafo < paragrafos.length) {
        var conteudo = textoDoQuadro.contents;
        var posTab = conteudo.indexOf("\t");
        if (posTab === -1) break;

        // Segurança: characters[posTab] pode falhar se o índice não bater por caracteres especiais
        try {
          textoDoQuadro.characters[posTab].contents = paragrafos[indiceParagrafo];
        } catch (eChar) {
          // 2) Fallback: usa GREP para achar a primeira tabulação (~t ou ~y ou \t) e substituir o achado
          app.findGrepPreferences = NothingEnum.nothing;
          app.changeGrepPreferences = NothingEnum.nothing;
          try {
            app.findGrepPreferences.findWhat = "(\\t|~t|~y)";
            var hits = textoDoQuadro.findGrep();
            if (!hits || hits.length === 0) break;
            hits[0].contents = paragrafos[indiceParagrafo];
          } finally {
            app.findGrepPreferences = NothingEnum.nothing;
            app.changeGrepPreferences = NothingEnum.nothing;
          }
        }

        indiceParagrafo++;
        contadorSubstituicao++;
      }

      // 3) Se não houver "\t" literal, ainda pode existir ~t/~y
      if (indiceParagrafo < paragrafos.length) {
        app.findGrepPreferences = NothingEnum.nothing;
        app.changeGrepPreferences = NothingEnum.nothing;
        try {
          app.findGrepPreferences.findWhat = "(~t|~y)";
          var hits2 = textoDoQuadro.findGrep();
          while (hits2 && hits2.length && indiceParagrafo < paragrafos.length) {
            hits2[0].contents = paragrafos[indiceParagrafo];
            indiceParagrafo++;
            contadorSubstituicao++;
            hits2 = textoDoQuadro.findGrep();
          }
        } finally {
          app.findGrepPreferences = NothingEnum.nothing;
          app.changeGrepPreferences = NothingEnum.nothing;
        }
      }
    }

    for (var i = 0; i < todasAsCaixas.length; i++) {
      if (indiceParagrafo >= paragrafos.length) break;

      var item = todasAsCaixas[i];

      if (item instanceof TextFrame && item.appliedObjectStyle) {
        var nomeEstilo = item.appliedObjectStyle.name;

        if (nomeEstilo === estilosAlvo[0] || nomeEstilo === estilosAlvo[1]) {
          // Só tenta se houver alguma tabulação
          var hasTab = false;
          try { hasTab = (item.contents && item.contents.indexOf("\t") !== -1); } catch(_){ hasTab = false; }

          if (hasTab) {
            substituirNoFrame(item);
          } else {
            // Pode não aparecer como "\t" no contents, mas existir ~t/~y
            substituirNoFrame(item);
          }
        }
      }
    }

    return {
      usados: contadorSubstituicao,
      sobraram: (paragrafos.length - indiceParagrafo),
      nextIndex: indiceParagrafo
    };
  }

  // ==========================
  // Reencadear quadros do documento mesclado
  // ==========================
  function reencadearTodosTextFrames(mergedDoc) {
    var allFrames = [];
    for (var p=0; p<mergedDoc.pages.length; p++) {
      var framesOnPage = mergedDoc.pages[p].textFrames;
      for (var f=0; f<framesOnPage.length; f++) allFrames.push(framesOnPage[f]);
    }
    if (!allFrames.length) throw new Error("Nenhum quadro de texto encontrado no documento mesclado.");

    var startFrame = null;
    try { if (mergedDoc.pages.length > 1 && mergedDoc.pages[1].textFrames.length) startFrame = mergedDoc.pages[1].textFrames[0]; } catch(_){}
    if (!startFrame) startFrame = allFrames[0];

    for (var i=0; i<allFrames.length; i++){
      try { allFrames[i].previousTextFrame = null; } catch(_){}
      try { allFrames[i].nextTextFrame = null; } catch(_){}
    }

    var ordered = [];
    for (var j=0; j<allFrames.length; j++) if (allFrames[j] !== startFrame) ordered.push(allFrames[j]);
    var cur = startFrame;
    for (var k=0; k<ordered.length; k++){
      try { cur.nextTextFrame = ordered[k]; } catch(_){}
      cur = ordered[k];
    }
    return startFrame;
  }

  // ==========================
  // Mesclar todos os .indd em um doc
  // ==========================
  // Alteração mínima: agora recebe startIndex e faz a substituição dentro do SRC
  // antes de duplicar para o docHost. Retorna nextIndex para continuar globalmente.
  function mesclarArquivosEmDocumento(listaPaths, rotuloNome, paragrafos, startIndex){
    var avisos = [];
    var docHost = app.documents.add();
    try { docHost.documentPreferences.facingPages = false; } catch(_){}
    try { docHost.allowPageShuffle = true; } catch(_){}
    try { docHost.spreads.everyItem().allowPageShuffle = true; } catch(_){}
    var idx = (typeof startIndex === "number" ? startIndex : 0);

    for (var a=0; a<listaPaths.length; a++) {
      var pth = listaPaths[a];
      try {
        var f = File(pth);
        if (!f.exists) { avisos.push("Arquivo não encontrado ("+rotuloNome+"): " + pth); continue; }
        var src = app.open(f);

        removerHyperlinksEDestinos(src);

        // ==========================
        // (NOVA ETAPA) Substitui TABs no documento SRC (em memória),
        // antes de duplicar as páginas para o docHost.
        // Fecha sem salvar, então o arquivo original no disco NÃO é alterado.
        // ==========================
        try {
          var rSubSrc = substituirTabsPorParagrafosNasCaixinhas(src, paragrafos, idx);
          idx = rSubSrc.nextIndex;
        } catch (eSubSrc) {
          avisos.push("Aviso: falha ao substituir TABs no arquivo fonte ("+rotuloNome+"): " + decodeURI(pth) + " :: " + eSubSrc);
        }

        var srcPages = [];
        try { srcPages = src.pages.everyItem().getElements(); } catch(_) { srcPages = []; }
        for (var spg = 0; spg < srcPages.length; spg++) {
          qcon_duplicatePageIntoDoc(srcPages[spg], docHost);
        }
        src.close(SaveOptions.NO);
      } catch (e) {
        avisos.push("Erro ao processar " + decodeURI(pth) + " ("+rotuloNome+"): " + e);
      }
    }

    if (docHost.pages.length < 1) {
      try { docHost.close(SaveOptions.NO); } catch(_){}
      throw new Error("Documento mesclado ("+rotuloNome+") ficou vazio.");
    }
    return {doc: docHost, avisos: avisos, nextIndex: idx};
  }

  // ==========================
  // Copiar story mesclada para o MIÔLO no quadro com rótulo
  // ==========================
  // Alteração mínima: não faz mais substituição no miolo (já foi feita nos SRCs).
  // Mantém retorno e resto da lógica intactos.
  function injetarNoMiolo(mergedDoc, mioloPath, quadroLabel, paragrafos){
    var mioloFile = File(mioloPath);
    if (!mioloFile.exists) throw new Error("Miolo não encontrado: " + mioloPath);

    var mioloDoc = app.open(mioloFile);

    removerHyperlinksEDestinos(mioloDoc);

    var destinoFrame = null, found = false;
    for (var mp=0; mp<mioloDoc.pages.length; mp++) {
      var frames = mioloDoc.pages[mp].textFrames;
      for (var mf=0; mf<frames.length; mf++) {
        if (frames[mf].label === quadroLabel) { destinoFrame=frames[mf]; found=true; break; }
      }
      if (found) break;
    }
    if (!destinoFrame) throw new Error("Quadro com rótulo '"+quadroLabel+"' não encontrado no miolo.");

    var startFrame = reencadearTodosTextFrames(mergedDoc);
    var storyOrigem = startFrame.parentStory || startFrame.texts[0];

    removerHyperlinksEDestinos(mergedDoc);

    storyOrigem.duplicate(LocationOptions.AFTER, destinoFrame.insertionPoints[0]);

    // ==========================
    // Substituições (TABs -> parágrafos)
    // REMOVIDO daqui, pois agora acontece nos documentos fonte (src) antes da mescla.
    // ==========================

    return mioloDoc;
  }

  // ==========================
  // Orquestra uma montagem (SL ou OP)
  // ==========================
  // Alteração mínima: mantém índice global de parágrafos por montagem (SL/OP),
  // e repassa para mesclarArquivosEmDocumento.
  function montarApostila(rotuloNome, listaPaths, mioloPath, quadroLabel, paragrafos, outputPath){
    var avisos = [];
    var prevUI = app.scriptPreferences.userInteractionLevel;
    app.scriptPreferences.userInteractionLevel = UserInteractionLevels.NEVER_INTERACT;

    try {
      // Índice global (por apostila) começa em 0, como antes
      var startIndex = 0;

      var res = mesclarArquivosEmDocumento(listaPaths, rotuloNome, paragrafos, startIndex);
      avisos = avisos.concat(res.avisos);

      var mioloDoc = injetarNoMiolo(res.doc, mioloPath, quadroLabel, paragrafos);

      // Alerta de "sobraram parágrafos" (mantendo o mesmo comportamento de aviso)
      try {
        var sobraram = (paragrafos.length - (res.nextIndex || 0));
        if (sobraram > 0) {
          alert("Aviso: sobraram " + sobraram + " parágrafo(s) do edital sem utilizar.");
        }
      } catch(_){}

      try { res.doc.close(SaveOptions.NO); } catch(_){}

      if (outputPath) {
        try {
          var outFile = qcon_uniqueOutputFile(outputPath);
          try { outFile.parent.create(); } catch(_){}
          mioloDoc.save(outFile);
        } catch (eSaveFinal) {
          avisos.push("Erro ao salvar " + rotuloNome + ": " + eSaveFinal);
        }
      }
      app.scriptPreferences.userInteractionLevel = prevUI;
      return {avisos: avisos, mioloDoc: mioloDoc};
    } catch (e) {
      app.scriptPreferences.userInteractionLevel = prevUI;
      alertErr("Falha ao montar " + rotuloNome + ".", e);
      return {avisos: avisos, mioloDoc: null};
    }
  }

  // ==========================
  // Montagem de Questões
  // Lógica portada do 03, adaptada para inserir no documento já montado
  // ==========================
  var QCON_AJUSTAR_LARGURA_AO_QUADRO = true;
  var QCON_INSERIR_TABELA_GABARITO = true;
  var QCON_FORCAR_LEADING_AUTO_120 = true;
  var QCON_EMBED_IMAGENS = true;
  var QCON_GIANT_HEIGHT_PT = 180000;
  var QCON_UNI_SPACES_CLASS = "\\u0009\\u0020\\u00A0\\u1680\\u2000-\\u200A\\u202F\\u205F\\u3000";
  var QCON_UNI_SPACES_RE = new RegExp("[" + QCON_UNI_SPACES_CLASS + "]+", "g");

  function qcon_uniqueOutputFile(pathStr) {
    var f = File(pathStr);
    if (!f.exists) return f;
    var parent = f.parent;
    var name = f.displayName || f.name;
    var m = name.match(/^(.*?)(\.[^.]*)?$/);
    var stem = m ? m[1] : name;
    var ext = (m && m[2]) ? m[2] : "";
    var i = 1;
    while (true) {
      var cand = File(parent.fsName + "/" + stem + "(" + i + ")" + ext);
      if (!cand.exists) return cand;
      i++;
    }
  }
  function qcon_resolveFile(pathStr, midiaFolder, jsonPath) {
    if (!pathStr) return null;
    try {
      var f0 = File(pathStr); if (f0.exists) return f0;
      var fLegacy = qcon_tryLegacyMediaRewrite(pathStr); if (fLegacy && fLegacy.exists) return fLegacy;
      if (midiaFolder) { var f1 = File(Folder(midiaFolder).fsName + "/" + pathStr); if (f1.exists) return f1; }
      var baseScript = File($.fileName).parent;
      var f2 = File(baseScript.fsName + "/" + pathStr); if (f2.exists) return f2;
      if (jsonPath) {
        var pJSON = File(jsonPath).parent;
        var f3 = File(pJSON.fsName + "/" + pathStr); if (f3.exists) return f3;
      }
    } catch(_){}
    return null;
  }
  function qcon_canonKey(p) {
    try {
      if (p instanceof File) return p.fsName.toLowerCase();
      return File(p).fsName.toLowerCase();
    } catch (_){ return String(p||"").toLowerCase(); }
  }
  function qcon_ajustarLargura(rect, quadro) {
    if (!QCON_AJUSTAR_LARGURA_AO_QUADRO) return;
    try {
      if (rect.graphics && rect.graphics.length > 0) {
        rect.graphics[0].horizontalScale = 100;
        rect.graphics[0].verticalScale   = 100;
      }
      rect.fit(FitOptions.FRAME_TO_CONTENT);
      var gb = rect.geometricBounds, w = gb[3] - gb[1];
      var wUtil = (function(q){
        try {
          var g = q.geometricBounds, wq = g[3] - g[1];
          var inset = q.textFramePreferences.insetSpacing;
          var left = inset.length === 4 ? inset[3] : inset[1] || 0;
          var right = inset.length === 4 ? inset[1] : inset[1] || 0;
          return Math.max(1, wq - left - right);
        } catch (_) { return 300; }
      })(quadro);
      if (w > wUtil && w > 0) {
        var fator = wUtil / w;
        rect.resize(
          CoordinateSpaces.INNER_COORDINATES,
          AnchorPoint.TOP_LEFT_ANCHOR,
          ResizeMethods.MULTIPLYING_CURRENT_DIMENSIONS_BY,
          [fator, fator]
        );
      }
    } catch (_) {}
  }
  function qcon_embedSePossivel(rect) {
    if (!QCON_EMBED_IMAGENS) return;
    try {
      if (rect.graphics && rect.graphics.length > 0) {
        var g = rect.graphics[0];
        if (g.itemLink) g.itemLink.unlink();
      }
    } catch (_){}
  }
  function qcon_collapseAllSpaces(s) { return String(s||"").replace(QCON_UNI_SPACES_RE, " "); }
  function qcon_stripNewlinesFromHTML(s) {
    s = String(s||"");
    s = s.replace(new RegExp("(?:[" + QCON_UNI_SPACES_CLASS + "])\\r?\\n+", "g"), function(m){ return m.replace(/\r?\n+/g,""); });
    s = s.replace(new RegExp("\\r?\\n+(?:[" + QCON_UNI_SPACES_CLASS + "])", "g"), function(m){ return m.replace(/\r?\n+/g,""); });
    s = s.replace(/\r?\n+/g, " ");
    return s;
  }
  function qcon_normalizeHtml(s) {
    if (!s) return "";
    s = s.replace(/<\s*strong\b/ig, "<b").replace(/<\s*\/\s*strong\s*>/ig, "</b>")
         .replace(/<\s*em\b/ig, "<i").replace(/<\s*\/\s*em\s*>/ig, "</i>");
    s = s.replace(/<span([^>]*?)style=["'][^"']*text-decoration\s*:\s*underline[^"']*["']([^>]*)>/ig, "<u>")
         .replace(/<\/\s*span\s*>/ig, "</u>");
    return s;
  }
  function qcon_decodeEntities(s) {
    if (!s) return "";
    return s.replace(/&nbsp;/g, " ").replace(/&#xA0;/g, " ")
            .replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">")
            .replace(/&quot;/g, "\"").replace(/&#39;/g, "'");
  }
  function qcon_stripOuterPForInline(html) {
    if (!html) return html;
    var s = String(html).replace(/^\s+/, "").replace(/\s+$/, "");
    s = s.replace(/^\s*<p[^>]*>\s*/i, "").replace(/\s*<\/p>\s*$/i, "");
    return s;
  }
  function qcon_hasBold(styleName)   { return /bold|negrito/i.test(styleName || ""); }
  function qcon_hasItalic(styleName) { return /italic|it[aá]lico|oblique/i.test(styleName || ""); }
  function qcon_pickVariant(family, wantB, wantI) {
    var order = [];
    if (wantB && wantI) order = ["Bold Italic","BoldItalic","Bold Italic MT","Negrito Itálico"];
    else if (wantB) order = ["Bold","Bold MT","Negrito"];
    else if (wantI) order = ["Italic","Oblique","Itálico"];
    else order = ["Regular","Roman","Normal"];
    for (var i=0;i<order.length;i++){
      var f = app.fonts.itemByName(family + "\t" + order[i]);
      if (f && f.isValid) return f;
    }
    try {
      var f2 = app.fonts.itemByName(family);
      if (f2 && f2.isValid) return f2;
    } catch(_){}
    return null;
  }
  function qcon_applyFamilyPreservingStyle(textObj, familyPreferred, familyFallback) {
    try {
      var ranges = textObj.textStyleRanges.everyItem().getElements();
      for (var i=0; i<ranges.length; i++) {
        var r = ranges[i];
        try {
          var st = r.fontStyle || "";
          var b = qcon_hasBold(st), it = qcon_hasItalic(st);
          var f = qcon_pickVariant(familyPreferred, b, it);
          if (!f && familyFallback) f = qcon_pickVariant(familyFallback, b, it);
          if (f) r.appliedFont = f;
        } catch(_){}
      }
    } catch(_){}
  }
  function qcon_applyInlineFormatting(quadro, start, end, state) {
    if (end < start) return;
    var rng = quadro.characters.itemByRange(start, end);
    try {
      var fam = null;
      try { fam = rng.appliedFont && rng.appliedFont.fontFamily; } catch(_){}
      if (fam) {
        var vf = qcon_pickVariant(fam, !!state.b, !!state.i);
        if (vf) rng.appliedFont = vf;
      }
    } catch(_){}
    try {
      var stNow = (rng.fontStyle || "");
      var hasB = /bold|negrito/i.test(stNow||"");
      var hasI = /italic|it[aá]lico|oblique/i.test(stNow||"");
      if ((!!state.b !== hasB) || (!!state.i !== hasI)) {
        var vf2 = qcon_pickVariant("Calibri", !!state.b, !!state.i) || qcon_pickVariant("Arial", !!state.b, !!state.i);
        if (vf2) rng.appliedFont = vf2;
      }
    } catch(_){}
    try { rng.underline = !!state.u; } catch(_){}
    try {
      if (state.sup) rng.position = Position.SUPERSCRIPT;
      else if (state.sub) rng.position = Position.SUBSCRIPT;
      else rng.position = Position.NORMAL;
    } catch(_){}
  }
  function qcon_insertHTMLIntoFrame(quadro, html, treatBreaks) {
    if (!html) return { endedWithBreak:false, endedWithP:false };
    html = qcon_normalizeHtml(qcon_stripNewlinesFromHTML(html));
    var re = /<\/?([a-zA-Z0-9]+)([^>]*)>|([^<]+)/g, m;
    var stack = [], state = {b:false,i:false,u:false,sup:false,sub:false};
    var lastWasBreak = false, endedWithP = false;
    while ((m = re.exec(html))) {
      if (m[3] != null) {
        var raw = qcon_decodeEntities(m[3]);
        var txt = qcon_collapseAllSpaces(raw);
        if (lastWasBreak) txt = txt.replace(new RegExp("^[" + QCON_UNI_SPACES_CLASS + "]+"), "");
        if (!txt) continue;
        var start = quadro.characters.length;
        quadro.insertionPoints[-1].contents = txt;
        var end = quadro.characters.length - 1;
        qcon_applyInlineFormatting(quadro, start, end, state);
        if (/[^\s]/.test(txt)) { lastWasBreak = false; endedWithP = false; }
      } else {
        var tag = (m[1] || "").toLowerCase();
        var isClose = (m[0].charAt(1) === "/");
        if (!isClose) {
          if (tag === "br") {
            if (treatBreaks && !lastWasBreak) {
              quadro.insertionPoints[-1].contents = "\r";
              lastWasBreak = true;
            }
            continue;
          }
          if (tag === "p") continue;
          if (tag === "b") { stack.push("b"); state.b = true; continue; }
          if (tag === "i") { stack.push("i"); state.i = true; continue; }
          if (tag === "u") { stack.push("u"); state.u = true; continue; }
          if (tag === "sup") { stack.push("sup"); state.sup = true; continue; }
          if (tag === "sub") { stack.push("sub"); state.sub = true; continue; }
        } else {
          if (tag === "p") {
            if (treatBreaks && !lastWasBreak) {
              quadro.insertionPoints[-1].contents = "\r";
              lastWasBreak = true;
            }
            endedWithP = true;
            continue;
          }
          for (var k = stack.length - 1; k >= 0; k--) { if (stack[k] === tag) { stack.splice(k, 1); break; } }
          state = {b:false,i:false,u:false,sup:false,sub:false};
          for (var j = 0; j < stack.length; j++) {
            var s = stack[j];
            if (s==="b") state.b=true; else if (s==="i") state.i=true; else if (s==="u") state.u=true;
            else if (s==="sup") state.sup=true; else if (s==="sub") state.sub=true;
          }
        }
      }
    }
    try {
      var ip = quadro.insertionPoints[-1];
      ip.position = Position.NORMAL;
      ip.underline = false;
    } catch(_){}
    return { endedWithBreak:lastWasBreak, endedWithP:endedWithP };
  }
  var QCON_DEBUG_LOG = File("C:/Users/Abner/Downloads/qcon_debug_log.txt");
  function qcon_debug(msg) {
  try {
    if (QCON_DEBUG_LOG.open("a")) {
      QCON_DEBUG_LOG.writeln(String(msg || ""));
      QCON_DEBUG_LOG.close();
    }
  } catch(_) {}
}
  function qcon_inserirTokenNoIndice(quadro, idx) {
    var token = "§§IMG_TOKEN_" + (Date.now()) + "_" + Math.floor(Math.random() * 1e9) + "§§";
    var story = null;
    try { story = (quadro && quadro.parentStory) ? quadro.parentStory : quadro; } catch(_) {}
    if (!story) story = quadro;
    story.insertionPoints[idx].contents = "\r" + token + "\r";
    return token;
}
  function qcon_findInStory(story, s) {
    if (!storyHasSearchableText(story) || !s) return [];
    app.findTextPreferences = NothingEnum.nothing;
    app.changeTextPreferences = NothingEnum.nothing;
    app.findTextPreferences.findWhat = String(s);
    var res = [];
    try { res = story.findText(); } catch(_) { res = []; }
    app.findTextPreferences = NothingEnum.nothing;
    app.changeTextPreferences = NothingEnum.nothing;
    return res || [];
  }
  function qcon_forEachAssocMapImageEntry(collection, callback) {
    if (!collection || !collection.length || !callback) return;
    for (var i = 0; i < collection.length; i++) {
      var item = collection[i] || {};
      var pathStr = "";
      var placeholder = "";
      if (typeof item === "string") {
        pathStr = item;
      } else {
        pathStr = item.path || item.caminho || "";
        placeholder = item.placeholder || item.alt || "";
      }
      callback(String(placeholder || ""), String(pathStr || ""), item);
    }
  }
  function qcon_placeGraphicIntoRect(rect, fileObj, quadro) {
  try {
    var placed = rect.place(fileObj);
    if (!placed || !(rect.graphics && rect.graphics.length > 0)) {
      qcon_debug("[PLACE-FAIL] sem graphic :: " + (fileObj ? fileObj.fsName : ""));
      try { rect.remove(); } catch(_){}
      return null;
    }
    try {
      rect.graphics[0].horizontalScale = 100;
      rect.graphics[0].verticalScale   = 100;
    } catch(eScale) {
      qcon_debug("[PLACE-WARN] scale :: " + eScale + " :: " + (fileObj ? fileObj.fsName : ""));
    }
    try { rect.fit(FitOptions.FRAME_TO_CONTENT); } catch(eFit) {
      qcon_debug("[PLACE-WARN] fit :: " + eFit + " :: " + (fileObj ? fileObj.fsName : ""));
    }
    try { qcon_embedSePossivel(rect); } catch(eEmbed) {
      qcon_debug("[PLACE-WARN] embed :: " + eEmbed + " :: " + (fileObj ? fileObj.fsName : ""));
    }
    return rect;
  } catch(ePlace) {
    qcon_debug("[PLACE-ERR] " + ePlace + " :: " + (fileObj ? fileObj.fsName : ""));
    try { rect.remove(); } catch(_){}
    return null;
  }
}
  function qcon_safePlaceInlineAtIP(ip, fileObj, quadro) {
  var ret = null;
  var hostFrame = null;
  try { if (ip && ip.parentTextFrames && ip.parentTextFrames.length) hostFrame = ip.parentTextFrames[0]; } catch(_) {}
  try {
    ret = ip.rectangles.add();
    ret.strokeWeight = 0;
    ret.contentType  = ContentType.GRAPHIC_TYPE;
    ret.anchoredObjectSettings.anchoredPosition = AnchorPosition.INLINE_POSITION;
    ret = qcon_placeGraphicIntoRect(ret, fileObj, hostFrame || quadro);
    if (ret) return ret;
  } catch(eInline) {
    qcon_debug('[INLINE-ERR] ' + eInline + ' :: ' + (fileObj ? fileObj.fsName : ''));
    try { if (ret) ret.remove(); } catch(_){}
  }

  ret = null;
  try {
    var page = null;
    try { if (hostFrame) page = hostFrame.parentPage; } catch(_) {}
    if (!page) {
      try { page = quadro.parentPage; } catch(_) {}
    }
    if (!page) {
      try { page = quadro.parent.parentPage; } catch(_) {}
    }
    if (!page) {
      try { page = app.activeWindow.activePage; } catch(_) {}
    }
    if (!page) {
      qcon_debug('[ANCHOR-FAIL] sem page :: ' + (fileObj ? fileObj.fsName : ''));
      return null;
    }
    var pgb = page.bounds;
    var top = pgb[0] + 12;
    var left = pgb[1] + 12;
    ret = page.rectangles.add();
    ret.strokeWeight = 0;
    ret.contentType  = ContentType.GRAPHIC_TYPE;
    ret.geometricBounds = [top, left, top + 10, left + 10];
    ret = qcon_placeGraphicIntoRect(ret, fileObj, hostFrame || quadro);
    if (!ret) {
      qcon_debug('[ANCHOR-FAIL] place page rect retornou null :: ' + (fileObj ? fileObj.fsName : ''));
      return null;
    }
    try {
      ret.anchoredObjectSettings.insertAnchoredObject(ip, AnchorPosition.INLINE_POSITION);
    } catch(eAnchor) {
      qcon_debug('[ANCHOR-ERR] ' + eAnchor + ' :: ' + (fileObj ? fileObj.fsName : ''));
      try { ret.remove(); } catch(_){}
      return null;
    }
    qcon_debug('[ANCHOR-OK] ' + (fileObj ? fileObj.fsName : ''));
    return ret;
  } catch(eFallback) {
    qcon_debug('[FALLBACK-ERR] ' + eFallback + ' :: ' + (fileObj ? fileObj.fsName : ''));
    try { if (ret) ret.remove(); } catch(_){}
  }
  return null;
}
  function qcon_placeImagemNoMarcador(quadro, marcador, fileObj) {
    var story = quadro.parentStory;
    if (!storyHasSearchableText(story) || !marcador) { qcon_debug("[MISS] marcador invalido :: " + marcador); return 0; }
    app.findTextPreferences = NothingEnum.nothing;
    app.changeTextPreferences = NothingEnum.nothing;
    app.findTextPreferences.findWhat = String(marcador);
    var found = [];
    try { found = story.findText(); } catch(_) { found = []; }
    app.findTextPreferences = NothingEnum.nothing;
    app.changeTextPreferences = NothingEnum.nothing;
    if (!found || found.length === 0) { qcon_debug("[MISS] placeholder nao encontrado :: " + marcador + " :: " + (fileObj ? fileObj.fsName : "")); return 0; }
    qcon_debug("[FOUND] " + marcador + " :: ocorrencias=" + found.length + " :: " + (fileObj ? fileObj.fsName : ""));
    var placedCount = 0;
    for (var i = found.length - 1; i >= 0; i--) {
      var token = null, hits = null;
      try {
        var tx = found[i];
        var idx = tx.insertionPoints[0].index;
        tx.remove();
        token = qcon_inserirTokenNoIndice(story, idx);
        hits = qcon_findInStory(story, token);
        if (!hits || hits.length === 0) { qcon_debug("[FAIL] token nao encontrado apos inserir :: " + marcador + " :: idx=" + idx); continue; }
        var ip = hits[0].insertionPoints[0];
        var ret = qcon_safePlaceInlineAtIP(ip, fileObj, quadro);
        try { hits[0].remove(); } catch(_){}
        if (ret) { placedCount++; qcon_debug("[OK] " + marcador + " :: idx=" + idx); } else { qcon_debug("[FAIL] place inline retornou null :: " + marcador + " :: idx=" + idx); }
      } catch(e) {
        qcon_debug("[ERR] " + marcador + " :: " + e);
        try {
          if (!hits || hits.length === 0) {
            var tmp = qcon_findInStory(story, token || "");
            if (tmp && tmp.length) { try { tmp[0].remove(); } catch(_){ } }
          } else { try { hits[0].remove(); } catch(_){ } }
        } catch(_){}
      }
    }
    qcon_debug("[DONE] " + marcador + " :: inseridas=" + placedCount);
    return placedCount;
  }
  function qcon_placeImagemNoFim(quadro, fileObj) {
    var story = quadro.parentStory;
    var token = null, hits = null;
    try {
      var idx = story.insertionPoints[-1].index;
      token = qcon_inserirTokenNoIndice(story, idx);
      hits = qcon_findInStory(story, token);
      if (!hits || hits.length === 0) { qcon_debug("[FALLBACK-FAIL] token final nao encontrado :: " + (fileObj ? fileObj.fsName : "")); return false; }
      var ip = hits[0].insertionPoints[0];
      var ret = qcon_safePlaceInlineAtIP(ip, fileObj, quadro);
      try { hits[0].remove(); } catch(_){}
      qcon_debug(ret ? "[FALLBACK-OK] " + (fileObj ? fileObj.fsName : "") : "[FALLBACK-FAIL] place inline final retornou null :: " + (fileObj ? fileObj.fsName : "")); return !!ret;
    } catch(e) {
      try {
        if (!hits || hits.length === 0) {
          var tmp = qcon_findInStory(story, token || "");
          if (tmp && tmp.length) { try { tmp[0].remove(); } catch(_){ } }
        } else { try { hits[0].remove(); } catch(_){ } }
      } catch(_){}
      return false;
    }
  }
  function qcon_aplicarBasico(tx) {
    try {
      tx.pointSize = 9.5;
      tx.firstLineIndent = "6mm";
      tx.leftIndent = "0mm"; tx.rightIndent = "0mm"; tx.lastLineIndent = "0mm";
      tx.spaceBefore = "0mm"; tx.spaceAfter = "0mm";
      tx.leading = Leading.AUTO; tx.autoLeading = 120;
      var sw = null;
      try { sw = tx.parent.parent.swatches.itemByName("[Black]"); if (!sw.isValid) sw = null; } catch(_){}
      if (!sw) { try { sw = tx.parent.parent.swatches.itemByName("Black"); } catch(_){} }
      if (sw && sw.isValid) tx.fillColor = sw;
    } catch(_) {}
  }
  function qcon_cleanupStory(storyRef) {
    try {
      if (!storyHasSearchableText(storyRef)) return;
      if (!storyHasSearchableText(storyRef)) return;
      app.findGrepPreferences = NothingEnum.nothing;
      app.changeGrepPreferences = NothingEnum.nothing;
      app.findGrepPreferences.findWhat = "§§IMG_TOKEN_[^§]+§§";
      var hits = storyRef.findGrep();
      for (var i=0; i<(hits||[]).length; i++) { try { hits[i].remove(); } catch(_){ } }
      app.findGrepPreferences = NothingEnum.nothing;
      app.changeGrepPreferences = NothingEnum.nothing;
    } catch(_){}
    try {
      var rects = storyRef.rectangles.everyItem().getElements();
      for (var r=rects.length-1; r>=0; r--) {
        var rr = rects[r];
        var noGraphic = !(rr.graphics && rr.graphics.length > 0);
        if (noGraphic) { try { rr.remove(); } catch(_){ } }
      }
    } catch(_){}
  }
  function qcon_resetScratchDoc(doc) {
    while (doc.pages.length > 1) { try { doc.pages[-1].remove(); } catch(_) { break; } }
    var p0 = doc.pages[0];
    try {
      var items = p0.allPageItems;
      for (var i = items.length - 1; i >= 0; i--) { try { items[i].remove(); } catch(_) {} }
    } catch(_){}
    try { doc.stories.everyItem().remove(); } catch(_){}
  }
  function qcon_createWorkbenchFrame(doc, gb, inset) {
    var p0 = doc.pages[0];
    var wb = p0.textFrames.add();
    wb.geometricBounds = [gb[0], gb[1], gb[0] + QCON_GIANT_HEIGHT_PT, gb[3]];
    try { wb.textFramePreferences.insetSpacing = inset.slice ? inset.slice(0) : inset; } catch(_){}
    wb.label = "workbench_quadro";
    return wb;
  }
  function qcon_removeAllReturnsAtEnd(storyRef) {
    try {
      while (storyRef.characters.length > 0 && storyRef.characters[-1].contents === "\r") storyRef.characters[-1].remove();
    } catch(_){}
  }
  function qcon_ensureSingleReturnAtEnd(storyRef) {
    try {
      while (storyRef.characters.length >= 2 &&
             storyRef.characters[-1].contents === "\r" &&
             storyRef.characters[-2].contents === "\r") {
        storyRef.characters[-1].remove();
      }
    } catch(_){}
  }
  function qcon_findFrameByLabel(docRef, quadroLabel) {
    for (var p = 0; p < docRef.pages.length; p++) {
      var frames = docRef.pages[p].textFrames;
      for (var f = 0; f < frames.length; f++) {
        if (frames[f].label === quadroLabel) return frames[f];
      }
    }
    return null;
  }
  function qcon_appendAnswerKey(docRef, anchorFrame, gb, inset, answers, afterMarker) {
    if (!QCON_INSERIR_TABELA_GABARITO || !answers.length) return;
    var story = anchorFrame.parentStory;
    var markerRange = findMarkerRange(story, afterMarker);
    var insertionPoint = markerRange ? markerRange.insertionPoints[-1] : story.insertionPoints[-1];
    insertionPoint.contents = "\r";
    ensureStoryFlow(docRef, anchorFrame, gb, inset);
    var tabela = insertionPoint.tables.add({ columnCount: 2, bodyRowCount: answers.length });
    try {
      tabela.storyOffset.paragraphs[0].justification = Justification.CENTER_ALIGN;
      tabela.storyOffset.paragraphs[0].leftIndent = 0;
      tabela.storyOffset.paragraphs[0].rightIndent = 0;
    } catch(_){}
    try {
      tabela.columns[0].width = "22mm";
      tabela.columns[1].width = "22mm";
      tabela.cells.everyItem().fillColor = docRef.swatches.item("None");
    } catch(_){}
    for (var r = 0; r < answers.length; r++) {
      var cNum = tabela.rows[r].cells[0], cRes = tabela.rows[r].cells[1];
      cNum.contents = (r + 1).toString();
      cRes.contents = answers[r] || "";
      try {
        cNum.texts[0].justification = Justification.CENTER_ALIGN;
        cRes.texts[0].justification = Justification.CENTER_ALIGN;
        cNum.texts[0].pointSize = 9.5;
        cRes.texts[0].pointSize = 9.5;
        cNum.texts[0].capitalization = Capitalization.ALL_CAPS;
        cRes.texts[0].capitalization = Capitalization.ALL_CAPS;
      } catch(_){}
    }
    try {
      var calReg  = app.fonts.itemByName("Calibri\tRegular");
      if (!calReg || !calReg.isValid) calReg = app.fonts.itemByName("Calibri");
      var calBold = app.fonts.itemByName("Calibri\tBold");
      if (!calBold || !calBold.isValid) calBold = calReg;
      if (calReg && calReg.isValid) tabela.cells.everyItem().texts.everyItem().appliedFont = calReg;
      for (var r2 = 0; r2 < answers.length; r2++) {
        try {
          tabela.rows[r2].cells[0].texts[0].appliedFont = calBold;
          tabela.rows[r2].cells[1].texts[0].appliedFont = calBold;
        } catch(_){}
      }
    } catch(_){}
    ensureStoryFlow(docRef, anchorFrame, gb, inset);
  }
  function appendQuestionsToDocExact(docRef, quadroLabel, questions, jsonPath) {
    if (!docRef || !docRef.isValid || !questions || !questions.length) return;
    var anchorFrame = qcon_findFrameByLabel(docRef, quadroLabel);
    if (!anchorFrame) throw new Error("Quadro de destino não encontrado para inserir questões.");
    var gbConteudo = anchorFrame.geometricBounds.slice(0);
    var insetConteudo = anchorFrame.textFramePreferences.insetSpacing.slice ? anchorFrame.textFramePreferences.insetSpacing.slice(0) : anchorFrame.textFramePreferences.insetSpacing;
    var targetStory = anchorFrame.parentStory;
    var caminhoJSON = jsonPath || "";
    var scratchDoc = app.documents.add();
    try { scratchDoc.documentPreferences.facingPages = false; } catch(_){}
    try { scratchDoc.allowPageShuffle = true; } catch(_){}
    try { scratchDoc.spreads.everyItem().allowPageShuffle = true; } catch(_){}
    var baseDoc = app.documents.add();
    try { baseDoc.documentPreferences.facingPages = false; } catch(_){}
    try { baseDoc.allowPageShuffle = true; } catch(_){}
    try { baseDoc.spreads.everyItem().allowPageShuffle = true; } catch(_){}
    scratchDoc.documentPreferences.pageWidth = docRef.documentPreferences.pageWidth;
    scratchDoc.documentPreferences.pageHeight = docRef.documentPreferences.pageHeight;
    baseDoc.documentPreferences.pageWidth = docRef.documentPreferences.pageWidth;
    baseDoc.documentPreferences.pageHeight = docRef.documentPreferences.pageHeight;

    function qcon_montarQuestaoNoScratch(q) {
        try { scratchDoc.documentPreferences.pageHeight = Math.max(docInfo.pageHeight, gbConteudo[0] + QCON_GIANT_HEIGHT_PT + 500); } catch(_){} 
        qcon_resetScratchDoc(scratchDoc);
        var wb = qcon_createWorkbenchFrame(scratchDoc, gbConteudo, insetConteudo);
      var mAno = q.Ano && q.Ano.toString().match(/20(2[0-7]|1|0)/);
      var _anoFmt = mAno ? mAno[0] : "";
      var banca = q.Banca || "";
      var mBA = banca.match(/^(.*?)\s*[-–—]\s*20(?:0|1|2[0-7])/i);
      if (mBA) banca = mBA[1];
      else {
        var idxSep = banca.search(/\s*[-–—]\s*/);
        if (idxSep > -1) banca = banca.substring(0, idxSep);
      }
      wb.contents = "";
      wb.insertionPoints[-1].contents = "\r\t" + (banca || "") + " - " + (_anoFmt || "") + "\r";

      if (hasValue(q.TextoAssociadoHTML)) {
        var infoTA = qcon_insertHTMLIntoFrame(wb, q.TextoAssociadoHTML, true);
        if (infoTA && infoTA.endedWithP) wb.insertionPoints[-1].contents = "\r";
        else wb.insertionPoints[-1].contents = "\r\r";
      } else if (hasValue(q.TextoAssociado)) {
        wb.insertionPoints[-1].contents = String(q.TextoAssociado) + "\r\r";
      }

      var h = q.EnunciadoHTML || "", p = q.Enunciado || "";
      if (hasValue(h)) { qcon_insertHTMLIntoFrame(wb, h, true); wb.insertionPoints[-1].contents = "\r"; }
      else { wb.insertionPoints[-1].contents = String(p || "") + "\r"; }
      qcon_ensureSingleReturnAtEnd(wb.parentStory);

      function addAlt(rotulo, html, plain) {
        qcon_ensureSingleReturnAtEnd(wb.parentStory);
        wb.insertionPoints[-1].contents = rotulo;
        if (hasValue(html)) qcon_insertHTMLIntoFrame(wb, qcon_stripOuterPForInline(html), true);
        else wb.insertionPoints[-1].contents = String(plain || "");
        qcon_removeAllReturnsAtEnd(wb.parentStory);
        wb.insertionPoints[-1].contents = "\r";
        qcon_ensureSingleReturnAtEnd(wb.parentStory);
      }

      var modalidadeCE = qcon_isCertoErrado(q);
      q.AlternativaA = limpaAlt(q.AlternativaA);
      q.AlternativaB = limpaAlt(q.AlternativaB);
      q.AlternativaC = limpaAlt(q.AlternativaC);
      q.AlternativaD = limpaAlt(q.AlternativaD);
      var eVal = (q.AlternativaE == null) ? "" : String(q.AlternativaE);
      var temEplain = (eVal !== "" && eVal.toLowerCase() !== "null");
      var temEhtml = hasValue(q.AlternativaEHTML);
      var temE = temEhtml || temEplain;
      if (temEplain) q.AlternativaE = limpaAlt(q.AlternativaE);

      if (modalidadeCE) {
        addAlt("(   ) ", "", String(q.AlternativaA || "CERTO").toUpperCase());
        addAlt("(   ) ", "", String(q.AlternativaB || "ERRADO").toUpperCase());
      } else {
        addAlt("(A) ", q.AlternativaAHTML, q.AlternativaA);
        addAlt("(B) ", q.AlternativaBHTML, q.AlternativaB);
        addAlt("(C) ", q.AlternativaCHTML, q.AlternativaC);
        addAlt("(D) ", q.AlternativaDHTML, q.AlternativaD);
        if (temE) addAlt("(E) ", q.AlternativaEHTML, q.AlternativaE);
      }

      try { qcon_aplicarBasico(wb.parentStory.texts[0]); } catch(_){} 
        ensureStoryFlow(scratchDoc, wb, gbConteudo, insetConteudo);
        var usadosInline = {};
      if (q.MapaImagens) {
        for (var key in q.MapaImagens) if (q.MapaImagens.hasOwnProperty(key)) {
          var caminho = q.MapaImagens[key];
          var fObj = qcon_resolveFile(caminho, null, caminhoJSON);
          if (!fObj) continue;
          var okCount = qcon_placeImagemNoMarcador(wb, String(key), fObj);
          if (okCount > 0) usadosInline[qcon_canonKey(fObj)] = true;
        }
      }
      try {
        if (q.TextoAssociadoImagensInfo && q.TextoAssociadoImagensInfo.length) {
          for (var ta = 0; ta < q.TextoAssociadoImagensInfo.length; ta++) {
            var info = q.TextoAssociadoImagensInfo[ta] || {};
            var marcador = info.placeholder != null ? String(info.placeholder) : "";
            var caminho2 = info.path || info.caminho || "";
            if (!marcador || !caminho2) continue;
            var f2 = qcon_resolveFile(caminho2, null, caminhoJSON);
            if (!f2) continue;
            var ok2 = qcon_placeImagemNoMarcador(wb, marcador, f2);
            if (ok2 > 0) usadosInline[qcon_canonKey(f2)] = true;
          }
        }
      } catch(_){}
      try {
        qcon_forEachAssocMapImageEntry(q.TextoAssociadoMapaImagens, function(marcador, caminho3) {
          if (!marcador || !caminho3) return;
          var f3 = qcon_resolveFile(caminho3, null, caminhoJSON);
          if (!f3) return;
          var ok3 = qcon_placeImagemNoMarcador(wb, marcador, f3);
          if (ok3 > 0) usadosInline[qcon_canonKey(f3)] = true;
        });
      } catch(_){}

      var usadosFallback = {};
      function placeFallbackOnce(pathStr) {
          if (!pathStr) return;
          var ff = qcon_resolveFile(pathStr, null, caminhoJSON);
          if (!ff) return;
          var key = qcon_canonKey(ff);
          if (usadosInline[key] || usadosFallback[key]) return;
          var ok = qcon_placeImagemNoFim(wb, ff);
          if (ok) usadosFallback[key] = true;
        }
      try {
        if (q.TextoAssociadoImagens && q.TextoAssociadoImagens.length) {
          for (var ti = 0; ti < q.TextoAssociadoImagens.length; ti++) placeFallbackOnce(q.TextoAssociadoImagens[ti]);
        }
      } catch(_){}
      try {
        qcon_forEachAssocMapImageEntry(q.TextoAssociadoMapaImagens, function(_marcador, caminho4) {
          if (caminho4) placeFallbackOnce(caminho4);
        });
      } catch(_){}
      if (q.Imagens && q.Imagens.length) {
        for (var k = 0; k < q.Imagens.length; k++) placeFallbackOnce(q.Imagens[k]);
      } else if (q.Imagem && q.Imagem !== "") {
        placeFallbackOnce(q.Imagem);
      }

      qcon_cleanupStory(wb.parentStory);
        try { scratchDoc.documentPreferences.pageHeight = docInfo.pageHeight; } catch(_){} 
        var outFrame = scratchDoc.pages[0].textFrames.add();
      outFrame.geometricBounds = gbConteudo.slice(0);
      try { outFrame.textFramePreferences.insetSpacing = insetConteudo.slice ? insetConteudo.slice(0) : insetConteudo; } catch(_){}
      outFrame.label = "conteudo";
      wb.parentStory.texts[0].move(LocationOptions.AT_BEGINNING, outFrame.insertionPoints[0]);
      try { wb.remove(); } catch(_){}
      ensureStoryFlow(scratchDoc, outFrame, gbConteudo, insetConteudo);
      try { qcon_applyFamilyPreservingStyle(outFrame.parentStory.texts[0], "Calibri", "Arial"); } catch(_){}
    }

    function qcon_moveScratchToBase() {
      var scratchPages = scratchDoc.pages.everyItem().getElements();
      for (var sp = 0; sp < scratchPages.length; sp++) {
        try { scratchPages[sp].duplicate(LocationOptions.AT_END, baseDoc.pages[-1]); } catch(_){}
      }
    }

    var respostas = [];
    try {
      for (var i = 0; i < questions.length; i++) {
        var q = questions[i];
        if (!q || !(hasValue(q.Enunciado) || hasValue(q.EnunciadoHTML))) continue;
        qcon_montarQuestaoNoScratch(q);
        qcon_moveScratchToBase();
        respostas.push(String(q.Gabarito || "").toUpperCase());
      }
      var allFrames = [];
      for (var p = 0; p < baseDoc.pages.length; p++) {
        var framesOnPage = baseDoc.pages[p].textFrames;
        for (var f = 0; f < framesOnPage.length; f++) allFrames.push(framesOnPage[f]);
      }
      if (!allFrames.length) return;
      for (var i2 = 0; i2 < allFrames.length; i2++) {
        try { allFrames[i2].previousTextFrame = null; } catch(_) {}
        try { allFrames[i2].nextTextFrame = null; } catch(_) {}
      }
      var firstFrame = allFrames[0];
      var cur = firstFrame;
      for (var j2 = 1; j2 < allFrames.length; j2++) {
        try { cur.nextTextFrame = allFrames[j2]; } catch(_) {}
        cur = allFrames[j2];
      }
      try { firstFrame.parentStory.recompose(); } catch(_){}

      var qStory = firstFrame.parentStory;
      var lines = qStory.lines, numeracao = 1;
      for (var j = 0; j < lines.length; j++) {
        var line = lines[j];
        var tabPosition = line.contents.indexOf("\t");
        if (tabPosition !== -1) {
          var newText = numeracao + ". " + line.contents.substring(tabPosition + 1);
          line.contents = newText;
          numeracao++;
        }
      }
      try {
        app.findGrepPreferences = NothingEnum.nothing;
        app.changeGrepPreferences = NothingEnum.nothing;
        app.findGrepPreferences.findWhat = "(Resposta:\\s*Alternativa\\s*[A-E])\\r(?!\\r)";
        app.changeGrepPreferences.changeTo = "$1\\r\\r";
        qStory.changeGrep();
        app.findGrepPreferences = NothingEnum.nothing;
        app.changeGrepPreferences = NothingEnum.nothing;
        app.findGrepPreferences.findWhat = "(Resposta:\\s*Alternativa\\s*[A-E])\\r{3,}";
        app.changeGrepPreferences.changeTo = "$1\\r\\r";
        qStory.changeGrep();
        app.findGrepPreferences = NothingEnum.nothing;
        app.changeGrepPreferences = NothingEnum.nothing;
      } catch(_){}
      var markerQuestoes = findMarkerRange(targetStory, "QUESTÕES") || findMarkerRange(targetStory, "QUESTOES");
      var markerGabarito = findMarkerRange(targetStory, "GABARITO");
      var insertAt = markerQuestoes ? markerQuestoes.insertionPoints[-1] : (markerGabarito ? markerGabarito.insertionPoints[0] : targetStory.insertionPoints[-1]);
      try { insertAt.contents = "\r"; insertAt = insertAt.parentStory.insertionPoints[insertAt.index]; } catch(_){}
      try {
        qStory.texts[0].duplicate(LocationOptions.AT_BEGINNING, insertAt);
      } catch(_) {
        qStory.texts[0].move(LocationOptions.AT_BEGINNING, insertAt);
      }
      ensureStoryFlow(docRef, anchorFrame, gbConteudo, insetConteudo);
      if (QCON_INSERIR_TABELA_GABARITO && respostas.length > 0) {
        qcon_appendAnswerKey(docRef, anchorFrame, gbConteudo, insetConteudo, respostas, "GABARITO");
      }
      if (QCON_FORCAR_LEADING_AUTO_120) {
        try {
          var stories = docRef.stories.everyItem().getElements();
          for (var s = 0; s < stories.length; s++) {
            stories[s].texts[0].leading = Leading.AUTO;
            stories[s].texts[0].autoLeading = 120;
          }
        } catch(_){}
      }
    } finally {
      try { baseDoc.close(SaveOptions.NO); } catch(_){}
      try { scratchDoc.close(SaveOptions.NO); } catch(_){}
    }
  }

  function qcon_getTemplateInfo(mioloPath, quadroLabel) {
    var mioloFile = File(mioloPath);
    if (!mioloFile.exists) throw new Error("Miolo não encontrado: " + mioloPath);
    var doc = app.open(mioloFile, false);
    try {
      var frame = qcon_findFrameByLabel(doc, quadroLabel);
      if (!frame) throw new Error("Quadro de destino não encontrado no miolo.");
      return {
        pageWidth: doc.documentPreferences.pageWidth,
        pageHeight: doc.documentPreferences.pageHeight,
        gb: frame.geometricBounds.slice(0),
        inset: frame.textFramePreferences.insetSpacing.slice ? frame.textFramePreferences.insetSpacing.slice(0) : frame.textFramePreferences.insetSpacing
      };
    } finally {
      try { doc.close(SaveOptions.NO); } catch(_){}
    }
  }

function qcon_createQuestionDocs(templateInfo, questions, jsonPath, prefix) {
    if (!questions || !questions.length) return { questionDocPath: "", answerDocPath: "" };

    function qcon_getBaseQuestionFile() {
      var p = "";
      try { p = app.extractLabel("script_cfg_base_path") || ""; } catch(_) {}
      if (p) {
        var f = File(p);
        if (f.exists) return f;
      }
      return null;
    }

    function qcon_prepareBaseDoc(docRef) {
      var frame = null;
      for (var t = 0; t < docRef.textFrames.length; t++) {
        try {
          if (docRef.textFrames[t].label === "conteudo") { frame = docRef.textFrames[t]; break; }
        } catch(_) {}
      }
      if (!frame) throw new Error("Quadro rotulado 'conteudo' não encontrado no BASE de questões.");
      var info = {
        gb: frame.geometricBounds.slice(0),
        inset: frame.textFramePreferences.insetSpacing.slice ? frame.textFramePreferences.insetSpacing.slice(0) : frame.textFramePreferences.insetSpacing,
        pageWidth: docRef.documentPreferences.pageWidth,
        pageHeight: docRef.documentPreferences.pageHeight
      };
      try { frame.remove(); } catch(_) {}
      return info;
    }

    var caminhoJSON = jsonPath || "";
    var baseFile = qcon_getBaseQuestionFile();
    var baseTemplateDoc = null;
    var scratchDoc = app.documents.add();
    var baseDoc = null;
    var answerDoc = null;
    var docInfo = null;
    var respostas = [];

    try {
      if (baseFile) {
        baseTemplateDoc = app.open(baseFile, false);
        docInfo = qcon_prepareBaseDoc(baseTemplateDoc);
        try { baseTemplateDoc.close(SaveOptions.NO); } catch(_){}
        baseTemplateDoc = null;
        baseDoc = app.documents.add();
        try { baseDoc.documentPreferences.facingPages = false; } catch(_){}
        try { baseDoc.allowPageShuffle = true; } catch(_){}
        try { baseDoc.spreads.everyItem().allowPageShuffle = true; } catch(_){}
        baseDoc.documentPreferences.pageWidth = docInfo.pageWidth;
        baseDoc.documentPreferences.pageHeight = docInfo.pageHeight;
      } else {
        baseDoc = app.documents.add();
        try { baseDoc.documentPreferences.facingPages = false; } catch(_){}
        try { baseDoc.allowPageShuffle = true; } catch(_){}
        try { baseDoc.spreads.everyItem().allowPageShuffle = true; } catch(_){}
        docInfo = {
          gb: templateInfo.gb.slice(0),
          inset: templateInfo.inset.slice ? templateInfo.inset.slice(0) : templateInfo.inset,
          pageWidth: templateInfo.pageWidth,
          pageHeight: templateInfo.pageHeight
        };
        baseDoc.documentPreferences.pageWidth = docInfo.pageWidth;
        baseDoc.documentPreferences.pageHeight = docInfo.pageHeight;
      }

      scratchDoc.documentPreferences.pageWidth = docInfo.pageWidth;
      scratchDoc.documentPreferences.pageHeight = docInfo.pageHeight;
      try { scratchDoc.documentPreferences.facingPages = false; } catch(_){}
      try { scratchDoc.allowPageShuffle = true; } catch(_){}
      try { scratchDoc.spreads.everyItem().allowPageShuffle = true; } catch(_){}

      var gbConteudo = docInfo.gb.slice(0);
      var insetConteudo = docInfo.inset.slice ? docInfo.inset.slice(0) : docInfo.inset;

      function qcon_montarQuestaoNoScratch(q) {
        try { scratchDoc.documentPreferences.pageHeight = Math.max(docInfo.pageHeight, gbConteudo[0] + QCON_GIANT_HEIGHT_PT + 500); } catch(_){} 
        qcon_resetScratchDoc(scratchDoc);
        var wb = qcon_createWorkbenchFrame(scratchDoc, gbConteudo, insetConteudo);
        var mAno = q.Ano && q.Ano.toString().match(/20(2[0-7]|1|0)/);
        var _anoFmt = mAno ? mAno[0] : "";
        var banca = q.Banca || "";
        var mBA = banca.match(/^(.*?)\s*[-–—]\s*20(?:0|1|2[0-7])/i);
        if (mBA) banca = mBA[1];
        else {
          var idxSep = banca.search(/\s*[-–—]\s*/);
          if (idxSep > -1) banca = banca.substring(0, idxSep);
        }
        wb.contents = "";
        wb.insertionPoints[-1].contents = "\r\t" + (banca || "") + " - " + (_anoFmt || "") + "\r";

        if (hasValue(q.TextoAssociadoHTML)) {
          var infoTA = qcon_insertHTMLIntoFrame(wb, q.TextoAssociadoHTML, true);
          if (infoTA && infoTA.endedWithP) wb.insertionPoints[-1].contents = "\r";
          else wb.insertionPoints[-1].contents = "\r\r";
        } else if (hasValue(q.TextoAssociado)) {
          wb.insertionPoints[-1].contents = String(q.TextoAssociado) + "\r\r";
        }

        if (hasValue(q.EnunciadoHTML)) {
          qcon_insertHTMLIntoFrame(wb, q.EnunciadoHTML, true);
          wb.insertionPoints[-1].contents = "\r";
        } else {
          wb.insertionPoints[-1].contents = String(q.Enunciado || "") + "\r";
        }
        qcon_ensureSingleReturnAtEnd(wb.parentStory);

        function addAlt(rotulo, html, plain) {
          qcon_ensureSingleReturnAtEnd(wb.parentStory);
          wb.insertionPoints[-1].contents = rotulo;
          if (hasValue(html)) qcon_insertHTMLIntoFrame(wb, qcon_stripOuterPForInline(html), true);
          else wb.insertionPoints[-1].contents = String(plain || "");
          qcon_removeAllReturnsAtEnd(wb.parentStory);
          wb.insertionPoints[-1].contents = "\r";
          qcon_ensureSingleReturnAtEnd(wb.parentStory);
        }

        var modalidadeCE = qcon_isCertoErrado(q);
      q.AlternativaA = limpaAlt(q.AlternativaA);
      q.AlternativaB = limpaAlt(q.AlternativaB);
      q.AlternativaC = limpaAlt(q.AlternativaC);
      q.AlternativaD = limpaAlt(q.AlternativaD);
      var eVal = (q.AlternativaE == null) ? "" : String(q.AlternativaE);
      var temEplain = (eVal !== "" && eVal.toLowerCase() !== "null");
      var temEhtml = hasValue(q.AlternativaEHTML);
      var temE = temEhtml || temEplain;
      if (temEplain) q.AlternativaE = limpaAlt(q.AlternativaE);

      if (modalidadeCE) {
        addAlt("(   ) ", "", String(q.AlternativaA || "CERTO").toUpperCase());
        addAlt("(   ) ", "", String(q.AlternativaB || "ERRADO").toUpperCase());
      } else {
        addAlt("(A) ", q.AlternativaAHTML, q.AlternativaA);
        addAlt("(B) ", q.AlternativaBHTML, q.AlternativaB);
        addAlt("(C) ", q.AlternativaCHTML, q.AlternativaC);
        addAlt("(D) ", q.AlternativaDHTML, q.AlternativaD);
        if (temE) addAlt("(E) ", q.AlternativaEHTML, q.AlternativaE);
      }

          try { qcon_aplicarBasico(wb.parentStory.texts[0]); } catch(_){} 
        ensureStoryFlow(scratchDoc, wb, gbConteudo, insetConteudo);
        var usadosInline = {};
        if (q.MapaImagens) {
          for (var key in q.MapaImagens) if (q.MapaImagens.hasOwnProperty(key)) {
            var caminho = q.MapaImagens[key];
            var fObj = qcon_resolveFile(caminho, null, caminhoJSON);
            if (!fObj) continue;
            var okCount = qcon_placeImagemNoMarcador(wb, String(key), fObj);
            if (okCount > 0) usadosInline[qcon_canonKey(fObj)] = true;
          }
        }
        try {
          if (q.ImagensInfo && q.ImagensInfo.length) {
            for (var ii = 0; ii < q.ImagensInfo.length; ii++) {
              var imgInfo = q.ImagensInfo[ii] || {};
              var marcadorImg = imgInfo.placeholder != null ? String(imgInfo.placeholder) : (imgInfo.alt != null ? String(imgInfo.alt) : "");
              var caminhoImg = imgInfo.path || imgInfo.caminho || "";
              if (!marcadorImg || !caminhoImg) continue;
              var fImg = qcon_resolveFile(caminhoImg, null, caminhoJSON);
              if (!fImg) continue;
              var okImg = qcon_placeImagemNoMarcador(wb, marcadorImg, fImg);
              if (okImg > 0) usadosInline[qcon_canonKey(fImg)] = true;
            }
          }
        } catch(_){}
        try {
          if (q.TextoAssociadoImagensInfo && q.TextoAssociadoImagensInfo.length) {
            for (var ta = 0; ta < q.TextoAssociadoImagensInfo.length; ta++) {
              var info = q.TextoAssociadoImagensInfo[ta] || {};
              var marcador = info.placeholder != null ? String(info.placeholder) : "";
              var caminho2 = info.path || info.caminho || "";
              if (!marcador || !caminho2) continue;
              var f2 = qcon_resolveFile(caminho2, null, caminhoJSON);
              if (!f2) continue;
              var ok2 = qcon_placeImagemNoMarcador(wb, marcador, f2);
              if (ok2 > 0) usadosInline[qcon_canonKey(f2)] = true;
            }
          }
        } catch(_){}
        try {
          qcon_forEachAssocMapImageEntry(q.TextoAssociadoMapaImagens, function(marcador, caminho3) {
            if (!marcador || !caminho3) return;
            var f3 = qcon_resolveFile(caminho3, null, caminhoJSON);
            if (!f3) return;
            var ok3 = qcon_placeImagemNoMarcador(wb, marcador, f3);
            if (ok3 > 0) usadosInline[qcon_canonKey(f3)] = true;
          });
        } catch(_){}

        var usadosFallback = {};
        function placeFallbackOnce(pathStr) {
          if (!pathStr) return;
          var ff = qcon_resolveFile(pathStr, null, caminhoJSON);
          if (!ff) return;
          var key = qcon_canonKey(ff);
          if (usadosInline[key] || usadosFallback[key]) return;
          var ok = qcon_placeImagemNoFim(wb, ff);
          if (ok) usadosFallback[key] = true;
        }
        try {
          if (q.TextoAssociadoImagens && q.TextoAssociadoImagens.length) {
            for (var ti = 0; ti < q.TextoAssociadoImagens.length; ti++) placeFallbackOnce(q.TextoAssociadoImagens[ti]);
          }
        } catch(_){}
        try {
          qcon_forEachAssocMapImageEntry(q.TextoAssociadoMapaImagens, function(_marcador, caminho4) {
            if (caminho4) placeFallbackOnce(caminho4);
          });
        } catch(_){}
        if (q.Imagens && q.Imagens.length) {
          for (var k = 0; k < q.Imagens.length; k++) placeFallbackOnce(q.Imagens[k]);
        } else if (q.Imagem && q.Imagem !== "") {
          placeFallbackOnce(q.Imagem);
        }

        qcon_cleanupStory(wb.parentStory);
        try { scratchDoc.documentPreferences.pageHeight = docInfo.pageHeight; } catch(_){} 
        var outFrame = scratchDoc.pages[0].textFrames.add();
        outFrame.geometricBounds = gbConteudo.slice(0);
        try { outFrame.textFramePreferences.insetSpacing = insetConteudo.slice ? insetConteudo.slice(0) : insetConteudo; } catch(_){}
        outFrame.label = "conteudo";
        wb.parentStory.texts[0].move(LocationOptions.AT_BEGINNING, outFrame.insertionPoints[0]);
        try { wb.remove(); } catch(_){}
        ensureStoryFlow(scratchDoc, outFrame, gbConteudo, insetConteudo);
        try { qcon_applyFamilyPreservingStyle(outFrame.parentStory.texts[0], "Calibri", "Arial"); } catch(_){}
      }

      for (var i = 0; i < questions.length; i++) {
        var q = questions[i];
        if (!q || !(hasValue(q.Enunciado) || hasValue(q.EnunciadoHTML))) continue;
        qcon_montarQuestaoNoScratch(q);
        var scratchPages = scratchDoc.pages.everyItem().getElements();
        for (var sp = 0; sp < scratchPages.length; sp++) qcon_duplicatePageIntoDoc(scratchPages[sp], baseDoc);
        respostas.push(String(q.Gabarito || "").toUpperCase());
      }

      var allFrames = [];
      for (var p = 0; p < baseDoc.pages.length; p++) {
        var framesOnPage = baseDoc.pages[p].textFrames;
        for (var f = 0; f < framesOnPage.length; f++) allFrames.push(framesOnPage[f]);
      }
      for (var i2 = 0; i2 < allFrames.length; i2++) {
        try { allFrames[i2].previousTextFrame = null; } catch(_) {}
        try { allFrames[i2].nextTextFrame = null; } catch(_) {}
      }
      if (allFrames.length) {
        var firstFrame = allFrames[0], cur = firstFrame;
        for (var j2 = 1; j2 < allFrames.length; j2++) {
          try { cur.nextTextFrame = allFrames[j2]; } catch(_) {}
          cur = allFrames[j2];
        }
        try { firstFrame.parentStory.recompose(); } catch(_){}
        var qStory = firstFrame.parentStory;
        var lines = qStory.lines, numeracao = 1;
        for (var j = 0; j < lines.length; j++) {
          var line = lines[j];
          var tabPosition = line.contents.indexOf("\t");
          if (tabPosition !== -1) {
            var newText = numeracao + ". " + line.contents.substring(tabPosition + 1);
            line.contents = newText;
            numeracao++;
          }
        }
      }

      var stamp = (new Date().getTime()) + "_" + prefix;
      var qFile = File(Folder.temp.fsName + "/qcon_questions_" + stamp + ".indd");
      var aFile = File(Folder.temp.fsName + "/qcon_answers_" + stamp + ".indd");
      try { if (qFile.exists) qFile.remove(); } catch(_){}
      try { if (aFile.exists) aFile.remove(); } catch(_){}
      baseDoc.save(qFile);
      try { baseDoc.close(SaveOptions.NO); } catch(_){}
      baseDoc = null;

      answerDoc = app.documents.add();
      try { answerDoc.documentPreferences.facingPages = false; } catch(_){}
      try { answerDoc.allowPageShuffle = true; } catch(_){}
      try { answerDoc.spreads.everyItem().allowPageShuffle = true; } catch(_){}
      answerDoc.documentPreferences.pageWidth = docInfo.pageWidth;
      answerDoc.documentPreferences.pageHeight = docInfo.pageHeight;
      var answerFrame = answerDoc.pages[0].textFrames.add();
      answerFrame.geometricBounds = docInfo.gb.slice(0);
      try { answerFrame.textFramePreferences.insetSpacing = docInfo.inset.slice ? docInfo.inset.slice(0) : docInfo.inset; } catch(_){}
      answerFrame.label = "conteudo";
      qcon_appendAnswerKey(answerDoc, answerFrame, docInfo.gb, docInfo.inset, respostas, null);
      answerDoc.save(aFile);

      return { questionDocPath: qFile.fsName, answerDocPath: aFile.fsName };
    } finally {
      try { if (baseTemplateDoc) baseTemplateDoc.close(SaveOptions.NO); } catch(_){}
      try { if (baseDoc) baseDoc.close(SaveOptions.NO); } catch(_){}
      try { if (answerDoc) answerDoc.close(SaveOptions.NO); } catch(_){}
      try { if (scratchDoc) scratchDoc.close(SaveOptions.NO); } catch(_){}
    }
  }

  function qcon_expandListWithQuestionDocs(items, resolverFn, questions, mioloPath, quadroLabel, jsonPath, prefix) {
    function normalizeSepTitle(v) {
      var s = String(v || "").toUpperCase();
      s = s.replace(/[ÁÀÂÃÄ]/g, "A").replace(/[ÉÈÊË]/g, "E").replace(/[ÍÌÎÏ]/g, "I").replace(/[ÓÒÔÕÖ]/g, "O").replace(/[ÚÙÛÜ]/g, "U").replace(/Ç/g, "C");
      return s;
    }
    var out = [];
    var tempFiles = [];
    var docs = (questions && questions.length) ? qcon_createQuestionDocs(qcon_getTemplateInfo(mioloPath, quadroLabel), questions, jsonPath, prefix) : { questionDocPath: "", answerDocPath: "" };
    if (docs.questionDocPath) tempFiles.push(docs.questionDocPath);
    if (docs.answerDocPath) tempFiles.push(docs.answerDocPath);
    for (var i = 0; i < items.length; i++) {
      var item = items[i] || {};
      var sourcePath = resolverFn(i, item);
      if (sourcePath) out.push(String(sourcePath));
      var sepTitle = normalizeSepTitle(item.sep_title);
      if (item.is_separator && sepTitle === "QUESTOES" && docs.questionDocPath) out.push(docs.questionDocPath);
      if (item.is_separator && sepTitle === "GABARITO" && docs.answerDocPath) out.push(docs.answerDocPath);
    }
    return { list: out, tempFiles: tempFiles };
  }

  // ==========================
  // Fluxo principal
  // ==========================
  var __oldInteractionLevel = null;
  try {
    var fJSON = openJsonFileDialog();
    if (!fJSON) { alert("Operação cancelada."); return; }
    try {
      __oldInteractionLevel = app.scriptPreferences.userInteractionLevel;
      app.scriptPreferences.userInteractionLevel = UserInteractionLevels.NEVER_INTERACT;
    } catch(_) {}

    var raw = readFileText(fJSON);
    var cfg = JSON.parse(raw);

    var rotulo   = cfg.rotulo_quadro_destino || "quadro_certo";
    var mioloSL  = cfg.miolo_sl || "";
    var mioloOP  = cfg.miolo_op || "";
    var doSL     = !!cfg.assemble_SL;
    var doOP     = !!cfg.assemble_OP;
    var questoes = (cfg.questoes_selected && cfg.questoes_selected.length) ? cfg.questoes_selected : [];
    var questoesSL = (cfg.questoes_selected_sl && cfg.questoes_selected_sl.length) ? cfg.questoes_selected_sl : questoes;
    var questoesOP = (cfg.questoes_selected_op && cfg.questoes_selected_op.length) ? cfg.questoes_selected_op : questoes;

    var paragrafos = [];
    if (cfg.edital_paragraphs && cfg.edital_paragraphs.length) {
      paragrafos = cfg.edital_paragraphs.slice(0);
    } else {
      var edRaw = cfg.edital_raw || "";
      var edNorm = normalizarQuebras(edRaw);
      paragrafos = dividirParagrafosSemVazios(edNorm);
    }

    var avisosFinais = [];
    var tempArtifacts = [];

    if (doSL) {
      var expSL = { list: [], tempFiles: [] };
      if (mioloSL) {
        expSL = qcon_expandListWithQuestionDocs(
          cfg.selected_files || [],
          function(idx, item){ return item && item.path ? String(item.path) : ""; },
          questoesSL,
          mioloSL,
          rotulo,
          fJSON.fsName,
          "sl"
        );
        tempArtifacts = tempArtifacts.concat(expSL.tempFiles || []);
      }
      if (!expSL.list.length && mioloSL) {
        avisosFinais.push("Lista SL vazia no JSON.");
      } else if (!mioloSL) {
        avisosFinais.push("Caminho do miolo SL ausente no JSON.");
      } else {
        var rSL = montarApostila("SL", expSL.list, mioloSL, rotulo, paragrafos, cfg.apostila_output_path_sl || "");
        avisosFinais = avisosFinais.concat(rSL.avisos || []);
      }
    }

    if (doOP) {
      var expOP = { list: [], tempFiles: [] };
      if (mioloOP) {
        expOP = qcon_expandListWithQuestionDocs(
          cfg.selected_files || [],
          function(idx, item){
            var rec = (cfg.mapping_OP && cfg.mapping_OP.length > idx) ? (cfg.mapping_OP[idx] || {}) : {};
            return rec.op ? String(rec.op) : "";
          },
          questoesOP,
          mioloOP,
          rotulo,
          fJSON.fsName,
          "op"
        );
        tempArtifacts = tempArtifacts.concat(expOP.tempFiles || []);
      }
      if (!expOP.list.length && mioloOP) {
        avisosFinais.push("Lista OP vazia no JSON.");
      } else if (!mioloOP) {
        avisosFinais.push("Caminho do miolo OP ausente no JSON.");
      } else {
        var rOP = montarApostila("OP", expOP.list, mioloOP, rotulo, paragrafos, cfg.apostila_output_path_op || "");
        avisosFinais = avisosFinais.concat(rOP.avisos || []);
      }
    }

    try {
      for (var tf = 0; tf < tempArtifacts.length; tf++) {
        var tmp = File(tempArtifacts[tf]);
        if (tmp.exists) tmp.remove();
      }
    } catch(_){}

    if (avisosFinais.length) alert("Concluído com avisos:\r\r" + avisosFinais.join("\r"));
    else alert("Tudo pronto!");

  } catch (eTop) {
    alertErr("Erro geral na execução.", eTop);
  }
  finally {
    try { if (__oldInteractionLevel !== null) app.scriptPreferences.userInteractionLevel = __oldInteractionLevel; } catch(_) {}
  }
})();






























