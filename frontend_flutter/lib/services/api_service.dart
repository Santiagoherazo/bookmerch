import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import 'package:http_parser/http_parser.dart';

/// FIX-SESSION: excepción tipada cuando el backend rechaza una nueva generación
/// porque ya hay un job activo en la GPU.
class GenerationInProgressException implements Exception {
  final String? activeDesignId;
  const GenerationInProgressException({this.activeDesignId});
  @override
  String toString() =>
      'GenerationInProgressException: design activo = $activeDesignId';
}

class ApiService {
  static String get _base {
    if (kIsWeb) return '';
    return const String.fromEnvironment('API_URL', defaultValue: 'http://localhost:9000');
  }

  /// Public base URL for building download links in the UI
  String get baseUrl => _base;

  /// URL base para Image.network — siempre absoluta.
  /// En web, _base es '' (rutas relativas para fetch/XHR), pero Image.network
  /// necesita una URL absoluta. Usamos Uri.base.origin para apuntar al mismo
  /// origen desde donde se sirve el frontend (nginx -> gateway proxy en /api/*).
  String get imageBaseUrl {
    if (!kIsWeb) return _base;
    try {
      return Uri.base.origin; // e.g. "http://localhost:3000"
    } catch (_) {
      return 'http://localhost:9000';
    }
  }

  /// Headers JSON. Acceso libre — sin cuentas: ya no lleva Authorization.
  Map<String, String> _authJson() => {
        'Content-Type': 'application/json',
      };

  /// Headers para pasarle a Image.network / CachedNetworkImage. Acceso
  /// libre — sin cuentas: siempre vacío, se deja el getter para no tener
  /// que tocar los call sites en gallery_screen/generate_screen.
  Map<String, String> get imageAuthHeaders => const {};

  // ── Books ──────────────────────────────────────────────────────────────

  Future<List<Map<String, dynamic>>> getBooks() async {
    try {
      final r = await http.get(
        Uri.parse('$_base/api/books'),
        headers: _authJson(),
      ).timeout(const Duration(seconds: 10));
      if (r.statusCode != 200) return [];
      final data = jsonDecode(r.body);
      if (data is! List) return [];
      return List<Map<String, dynamic>>.from(data);
    } catch (_) {
      return [];
    }
  }

  /// Upload con seguimiento de progreso — llama [onProgress] con 0..1
  Future<Map<String, dynamic>> uploadBook(
    List<int> bytes,
    String filename, {
    void Function(double)? onProgress,
  }) async {
    final uri = Uri.parse('$_base/api/books/upload');
    final req = http.MultipartRequest('POST', uri);
    req.files.add(http.MultipartFile.fromBytes(
      'file', bytes,
      filename: filename,
      contentType: MediaType('application', filename.toLowerCase().endsWith('.pdf') ? 'pdf' : 'octet-stream'),
    ));

    onProgress?.call(0.1);
    // FIX v38-MED: añadir timeout al upload para evitar espera indefinida con archivos grandes
    final resp = await req.send().timeout(const Duration(seconds: 300));
    onProgress?.call(0.9);
    final body = await resp.stream.bytesToString();
    onProgress?.call(1.0);

    if (resp.statusCode >= 400) {
      String detail = 'Error del servidor (${resp.statusCode})';
      try {
        final err = jsonDecode(body);
        if (err is Map && err['detail'] != null) detail = err['detail'].toString();
      } catch (_) {}
      throw Exception(detail);
    }

    return jsonDecode(body);
  }

  Future<Map<String, dynamic>> analyzeBook(String bookId, {String? clientBrief}) async {
    final body = clientBrief != null && clientBrief.trim().isNotEmpty
        ? {'client_brief': clientBrief.trim()}
        : <String, dynamic>{};
    final r = await http.post(
      Uri.parse('$_base/api/books/$bookId/analyze'),
      headers: _authJson(),
      body: jsonEncode(body),
    ).timeout(const Duration(seconds: 30));
    if (r.statusCode >= 400) {
      Map<String, dynamic> err = {};
      try { err = jsonDecode(r.body); } catch (_) {}
      throw Exception(err['detail'] ?? 'Error iniciando análisis (${r.statusCode})');
    }
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> getBookStatus(String bookId) async {
    try {
      final r = await http.get(
        Uri.parse('$_base/api/books/$bookId/status'),
        headers: _authJson(),
      ).timeout(const Duration(seconds: 15));
      if (r.statusCode != 200) {
        // FIX: antes esto devolvía {'status':'error'} SIN mensaje, y la UI
        // mostraba "Error desconocido" sin importar si el problema real era
        // un 404, un 500 del servidor, o un timeout de red — imposible de
        // diagnosticar. Ahora se propaga el código y, si el backend mandó
        // detail, el mensaje real.
        String detail = 'HTTP ${r.statusCode}';
        try {
          final err = jsonDecode(r.body);
          if (err is Map && err['detail'] != null) detail = err['detail'].toString();
        } catch (_) {}
        // Un 5xx es un problema pasajero del servidor (vale la pena reintentar);
        // un 404 significa que el libro realmente no existe (no tiene sentido
        // seguir insistiendo).
        final isTransient = r.statusCode >= 500;
        return {
          'status': 'error', 'progress': 0, 'transient': isTransient,
          'error': 'Error consultando estado: $detail',
        };
      }
      return jsonDecode(r.body) as Map<String, dynamic>;
    } catch (e) {
      // v59.3: marcado como 'transient' — esto es un fallo de ESTA consulta
      // puntual (timeout, red caída un instante), no necesariamente de que
      // el análisis en el backend haya fallado. El polling loop debe
      // reintentar unas cuantas veces antes de darse por vencido, en vez de
      // mostrar un error terminal por un solo hiccup de red.
      return {
        'status': 'error', 'progress': 0, 'transient': true,
        'error': 'No se pudo conectar con el servidor: $e',
      };
    }
  }

  /// Encola generación de 15 ideas adicionales para el mismo libro.
  Future<Map<String, dynamic>> requestMoreIdeas(String bookId,
      {String? clientBrief}) async {
    final body = clientBrief != null && clientBrief.trim().isNotEmpty
        ? {'client_brief': clientBrief.trim()}
        : <String, dynamic>{};
    final r = await http.post(
      Uri.parse('$_base/api/books/$bookId/more-ideas'),
      headers: _authJson(),
      body: jsonEncode(body),
    ).timeout(const Duration(seconds: 30));
    if (r.statusCode >= 400) {
      Map<String, dynamic> err = {};
      try { err = jsonDecode(r.body); } catch (_) {}
      throw Exception(err['detail'] ?? 'Error solicitando más ideas (${r.statusCode})');
    }
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  // ── Designs ────────────────────────────────────────────────────────────

  Future<List<Map<String, dynamic>>> getDesigns({String? bookId}) async {
    try {
      final url = bookId != null
          ? '$_base/api/designs?book_id=$bookId'
          : '$_base/api/designs';
      final r = await http.get(Uri.parse(url), headers: _authJson())
          .timeout(const Duration(seconds: 10));
      if (r.statusCode != 200) return [];
      final data = jsonDecode(r.body);
      if (data is! List) return [];
      return List<Map<String, dynamic>>.from(data);
    } catch (_) { return []; }
  }

  Future<Map<String, dynamic>> generateDesign({
    required String bookId,
    required int ideaIndex,
    required String garment,
    required String style,
    String customPrompt    = '',
    String learnedStyleId  = '',
    String garmentColor    = '1A1A1A',  // FIX: faltaba — el color elegido en UI nunca llegaba al backend
    String trendKey        = '',         // FIX: tendencia seleccionada en Skills/Studio
  }) async {
    final body = {
      'book_id':          bookId,
      'idea_index':       ideaIndex,
      'garment':          garment,
      'style':            style,
      'custom_prompt':    customPrompt,
      'learned_style_id': learnedStyleId,
      'garment_color':    garmentColor,  // FIX: incluir color de prenda en el request
      'trend_key':        trendKey,       // FIX: incluir tendencia en el request
    };
    final r = await http.post(
      Uri.parse('$_base/api/designs/generate'),
      headers: _authJson(),
      body: jsonEncode(body),
    ).timeout(const Duration(seconds: 30));
    if (r.statusCode == 409) {
      // FIX-SESSION: hay una generación activa — devolver info estructurada
      Map<String, dynamic> err = {};
      try { err = jsonDecode(r.body); } catch (_) {}
      final detail = err['detail'];
      final activeId = (detail is Map) ? detail['design_id'] as String? : null;
      throw GenerationInProgressException(activeDesignId: activeId);
    }
    if (r.statusCode >= 400) {
      Map<String, dynamic> err = {};
      try { err = jsonDecode(r.body); } catch (_) {}
      throw Exception(err['detail'] ?? 'Error generando diseño (${r.statusCode})');
    }
    return jsonDecode(r.body);
  }

  /// FIX-SESSION: consultar si hay una generación activa
  Future<String?> getActiveGenerationSession() async {
    try {
      final r = await http.get(
        Uri.parse('$_base/api/designs/generation/session'),
        headers: _authJson(),
      ).timeout(const Duration(seconds: 10));
      if (r.statusCode == 200) {
        final body = jsonDecode(r.body) as Map<String, dynamic>;
        if (body['active'] == true) return body['design_id'] as String?;
      }
    } catch (_) {}
    return null;
  }

  Future<Map<String, dynamic>> getDesignStatus(String designId) async {
    try {
      final r = await http.get(
        Uri.parse('$_base/api/designs/$designId'),
        headers: _authJson(),
      ).timeout(const Duration(seconds: 10));
      if (r.statusCode != 200) return {'status': 'error', 'error': 'HTTP ${r.statusCode}'};
      return jsonDecode(r.body) as Map<String, dynamic>;
    } catch (e) {
      return {'status': 'error', 'error': e.toString()};
    }
  }

  /// Aprueba un diseño en AWAITING_APPROVAL — dispara la remoción de fondo
  /// (rembg) y genera el asset de impresión final (fondo transparente).
  Future<Map<String, dynamic>> approveDesign(String designId) async {
    final r = await http.post(
      Uri.parse('$_base/api/designs/$designId/approve'),
      headers: _authJson(),
    ).timeout(const Duration(seconds: 30));
    if (r.statusCode >= 400) {
      Map<String, dynamic> err = {};
      try { err = jsonDecode(r.body) as Map<String, dynamic>; } catch (_) {}
      throw Exception(err['detail']?.toString() ?? 'Error al aprobar el diseño (HTTP ${r.statusCode})');
    }
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  Future<void> deleteDesign(String designId) async {
    final r = await http.delete(
      Uri.parse('$_base/api/designs/$designId'),
      headers: _authJson(),
    ).timeout(const Duration(seconds: 15));
    if (r.statusCode >= 400) {
      Map<String, dynamic> err = {};
      try { err = jsonDecode(r.body); } catch (_) {}
      throw Exception(err['detail'] ?? 'Error eliminando diseño (${r.statusCode})');
    }
  }

  // FIX-GALLERY: usar imageBaseUrl (siempre absoluta) para que CachedNetworkImage
  // funcione en web donde _base es '' (relativo). Sin esto, las imágenes en la
  // galería no cargan porque CachedNetworkImage no acepta paths relativos.
  String designImageUrl(String designId) => '$imageBaseUrl/api/designs/$designId/image';
  String designImageBackUrl(String designId) => '$imageBaseUrl/api/designs/$designId/image/back';

  // ── Auto-match de estilo para una idea ────────────────────────────────
  Future<Map<String, dynamic>?> matchStyleToIdea(Map<String, dynamic> idea) async {
    try {
      final resp = await http.post(
        Uri.parse('$_base/api/skills/styles/match'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'idea': idea}),
      );
      if (resp.statusCode != 200) return null;
      final data = jsonDecode(resp.body) as Map<String, dynamic>;
      return data['match'] as Map<String, dynamic>?;
    } catch (_) {
      return null;
    }
  }

  /// Genera catálogo PDF con los diseños seleccionados.
  Future<Map<String, dynamic>> generateCatalog({
    required List<String> designIds,
    String watermark = 'BookMerch Studio',
  }) async {
    final body = {
      'design_ids': designIds,
      'watermark': watermark,
    };
    final r = await http.post(
      Uri.parse('$_base/api/designs/catalog'),
      headers: _authJson(),
      body: jsonEncode(body),
    ).timeout(const Duration(seconds: 60));
    if (r.statusCode >= 400) {
      Map<String, dynamic> err = {};
      try { err = jsonDecode(r.body); } catch (_) {}
      throw Exception(err['detail'] ?? 'Error generando catálogo (${r.statusCode})');
    }
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  String catalogUrl(String filename) => '$_base/api/designs/catalog/$filename';

  // ── Skills ─────────────────────────────────────────────────────────────

  Future<Map<String, dynamic>> getSkills() async {
    try {
      final r = await http.get(Uri.parse('$_base/api/skills/'))
          .timeout(const Duration(seconds: 10));
      if (r.statusCode != 200) return {};
      return jsonDecode(r.body) as Map<String, dynamic>;
    } catch (_) { return {}; }
  }

  Future<List<Map<String, dynamic>>> getTrends() async {
    try {
      final r = await http.get(Uri.parse('$_base/api/skills/trends'))
          .timeout(const Duration(seconds: 10));
      if (r.statusCode != 200) return [];
      final data = jsonDecode(r.body);
      if (data is! Map || data['trends'] == null) return [];
      return List<Map<String, dynamic>>.from(data['trends'] as List);
    } catch (_) { return []; }
  }

  // ── Trends CRUD ─────────────────────────────────────────────────────────

  Future<Map<String, dynamic>> createTrend({
    required String label,
    required String promptSuffix,
    String negativeSuffix = '',
    int commercialScore = 7,
    String category = 'custom',
    List<String> tags = const [],
  }) async {
    final r = await http.post(
      Uri.parse('$_base/api/skills/trends'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'label': label,
        'prompt_suffix': promptSuffix,
        'negative_suffix': negativeSuffix,
        'commercial_score': commercialScore,
        'category': category,
        'tags': tags,
      }),
    ).timeout(const Duration(seconds: 10));
    if (r.statusCode >= 400) {
      final err = jsonDecode(r.body);
      throw Exception(err['detail'] ?? 'Error al crear tendencia (${r.statusCode})');
    }
    return Map<String, dynamic>.from(jsonDecode(r.body)['trend'] as Map);
  }

  Future<Map<String, dynamic>> updateTrend(String trendId, Map<String, dynamic> fields) async {
    final r = await http.put(
      Uri.parse('$_base/api/skills/trends/$trendId'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode(fields),
    ).timeout(const Duration(seconds: 10));
    if (r.statusCode >= 400) {
      final err = jsonDecode(r.body);
      throw Exception(err['detail'] ?? 'Error al actualizar tendencia (${r.statusCode})');
    }
    return Map<String, dynamic>.from(jsonDecode(r.body)['trend'] as Map);
  }

  Future<void> deleteTrend(String trendId) async {
    final r = await http.delete(Uri.parse('$_base/api/skills/trends/$trendId'))
        .timeout(const Duration(seconds: 10));
    if (r.statusCode >= 400) {
      final err = jsonDecode(r.body);
      throw Exception(err['detail'] ?? 'Error al eliminar tendencia (${r.statusCode})');
    }
  }

  Future<void> resetTrends() async {
    await http.post(Uri.parse('$_base/api/skills/trends/reset'))
        .timeout(const Duration(seconds: 10));
  }

  // ── Learned Styles ────────────────────────────────────────────────────

  Future<List<Map<String, dynamic>>> getLearnedStyles() async {
    // FIX API 1: Manejo robusto de errores — si el backend devuelve error
    // o HTML (ej. durante arranque), retornamos lista vacía en vez de crashear.
    try {
      final r = await http.get(Uri.parse('$_base/api/skills/learned-styles'));
      if (r.statusCode != 200) return [];
      final data = jsonDecode(r.body);
      if (data == null || data['styles'] == null) return [];
      return List<Map<String, dynamic>>.from(data['styles'] as List);
    } catch (_) {
      return [];
    }
  }

  Future<void> deleteLearnedStyle(String styleId) async {
    // FIX API 2: Verificar status code al eliminar estilo.
    final r = await http.delete(Uri.parse('$_base/api/skills/learned-styles/$styleId'));
    if (r.statusCode >= 400) {
      Map<String, dynamic> err = {};
      try { err = jsonDecode(r.body); } catch (_) {}
      throw Exception(err['detail'] ?? 'Error al eliminar estilo (${r.statusCode})');
    }
  }

  Future<Map<String, dynamic>> learnStyle({
    required String name,
    required String garmentType,
    List<int>? frontBytes,
    String? frontFilename,
    List<int>? backBytes,
    String? backFilename,
  }) async {
    final req = http.MultipartRequest(
        'POST', Uri.parse('$_base/api/skills/learn-style'));
    req.fields['name']         = name;
    req.fields['garment_type'] = garmentType;

    if (frontBytes != null && frontFilename != null) {
      req.files.add(http.MultipartFile.fromBytes(
          'front', frontBytes, filename: frontFilename));
    }
    if (backBytes != null && backFilename != null) {
      req.files.add(http.MultipartFile.fromBytes(
          'back', backBytes, filename: backFilename));
    }

    final resp = await req.send();
    final body = await resp.stream.bytesToString();
    if (resp.statusCode >= 400) {
      Map<String, dynamic> err = {};
      try { err = jsonDecode(body); } catch (_) {}
      throw Exception(err['detail'] ?? 'Error del servidor (${resp.statusCode})');
    }
    return jsonDecode(body);
  }

  Future<Map<String, dynamic>> buildTrendPrompt({
    required String basePrompt,
    required String trendKey,
    String style = 'lineart',
    String garment = 'tshirt',
    String? learnedStyleId,
  }) async {
    final body = {
      'base_prompt': basePrompt,
      'trend_key': trendKey,
      'style': style,
      'garment': garment,
      if (learnedStyleId != null) 'learned_style_id': learnedStyleId,
    };
    final r = await http.post(
      Uri.parse('$_base/api/skills/trends/build-prompt'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode(body),
    ).timeout(const Duration(seconds: 15));
    if (r.statusCode >= 400) throw Exception('Error construyendo prompt (${r.statusCode})');
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> getCommercialPack({
    required String designName,
    List<String> colors = const [],
    String style = 'lineart',
    List<String> garments = const ['tshirt', 'hoodie', 'totebag'],
  }) async {
    final body = {
      'design_name': designName,
      'colors': colors,
      'style': style,
      'garments': garments,
    };
    final r = await http.post(
      Uri.parse('$_base/api/skills/commercial-pack'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode(body),
    ).timeout(const Duration(seconds: 15));
    if (r.statusCode >= 400) throw Exception('Error generando especificaciones (${r.statusCode})');
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  // ── Jobs ───────────────────────────────────────────────────────────────

  Future<Map<String, dynamic>> getJobStatus(String jobId) async {
    try {
      final r = await http.get(Uri.parse('$_base/api/jobs/$jobId'))
          .timeout(const Duration(seconds: 5));
      if (r.statusCode != 200) return {'status': 'unknown'};
      return jsonDecode(r.body) as Map<String, dynamic>;
    } catch (_) { return {'status': 'unknown'}; }
  }

  // ── Outputs ────────────────────────────────────────────────────────────

  String imageUrl(String filename) => '$_base/outputs/$filename';

  // ── Health / Service Monitor ───────────────────────────────────────────

  Future<Map<String, dynamic>> healthDeep() async {
    try {
      final r = await http
          .get(Uri.parse('$_base/health/deep'))
          .timeout(const Duration(seconds: 5));
      if (r.statusCode == 200) return jsonDecode(r.body);
      return {'status': 'degraded', 'redis': false};
    } catch (_) {
      return {'status': 'offline', 'redis': false};
    }
  }

  Future<Map<String, dynamic>> ollamaStatus() async {
    try {
      final r = await http
          .get(Uri.parse('$_base/api/health/ollama'))
          .timeout(const Duration(seconds: 12));
      if (r.statusCode == 200) return jsonDecode(r.body);
      return {'running': false};
    } catch (_) {
      return {'running': false};
    }
  }

  Future<Map<String, dynamic>> comfyuiStatus() async {
    try {
      final r = await http
          .get(Uri.parse('$_base/api/health/comfyui'))
          .timeout(const Duration(seconds: 6));
      if (r.statusCode == 200) return jsonDecode(r.body);
      return {'running': false};
    } catch (_) {
      return {'running': false};
    }
  }

  Future<Map<String, dynamic>> workerStatus() async {
    try {
      final r = await http
          .get(Uri.parse('$_base/api/health/worker'))
          .timeout(const Duration(seconds: 5));
      if (r.statusCode == 200) return jsonDecode(r.body);
      return {'running': false};
    } catch (_) {
      return {'running': false};
    }
  }

  // ── GPU Monitor ────────────────────────────────────────────────────────

  Future<Map<String, dynamic>> gpuStatus() async {
    try {
      final r = await http
          .get(Uri.parse('$_base/api/gpu/status'))
          .timeout(const Duration(seconds: 6));
      if (r.statusCode == 200) return jsonDecode(r.body);
    } catch (_) {}
    return {
      'ollama':  {'running': false, 'loaded_model': null, 'vram_used_mb': 0, 'models_available': []},
      'comfyui': {'running': false, 'queue_pending': 0, 'queue_running': 0, 'current_task': null},
      'gpu':     {'vram_total_mb': 0, 'vram_used_mb': 0, 'vram_free_mb': 0},
    };
  }

  /// v59.2: ping real (no estado cacheado) — confirma que Ollama responde
  /// Y que el modelo configurado (settings.OLLAMA_MODEL) está realmente
  /// descargado, no solo que el servicio está arriba.
  Future<Map<String, dynamic>> pingOllama() async {
    try {
      final r = await http
          .get(Uri.parse('$_base/api/jobs/ping-ollama'), headers: _authJson())
          .timeout(const Duration(seconds: 8));
      if (r.statusCode == 200) return jsonDecode(r.body) as Map<String, dynamic>;
    } catch (_) {}
    return {'ok': false, 'model_ready': false, 'error': 'No se pudo conectar'};
  }

  Future<Map<String, dynamic>> pingFlux() async {
    try {
      final r = await http
          .get(Uri.parse('$_base/api/jobs/ping-flux'), headers: _authJson())
          .timeout(const Duration(seconds: 8));
      if (r.statusCode == 200) return jsonDecode(r.body) as Map<String, dynamic>;
    } catch (_) {}
    return {'ok': false, 'error': 'No se pudo conectar'};
  }

  Future<Map<String, dynamic>> ideaStats() async {
    try {
      final r = await http
          .get(Uri.parse('$_base/api/gpu/ideas/stats'))
          .timeout(const Duration(seconds: 5));
      if (r.statusCode == 200) return jsonDecode(r.body);
    } catch (_) {}
    return {'total_generated': 0, 'total_selected': 0, 'top_generated': [], 'top_selected': []};
  }

  Future<void> recordIdeaSelected(String ideaName, String ideaType) async {
    try {
      final uri = Uri.parse('$_base/api/gpu/ideas/${Uri.encodeComponent(ideaName)}/select'
          '?idea_type=${Uri.encodeComponent(ideaType)}');
      await http.post(uri).timeout(const Duration(seconds: 3));
    } catch (_) {}
  }

  // ── Log API ────────────────────────────────────────────────────────────

  static const logServices = ['worker', 'ollama', 'comfyui', 'redis', 'backend', 'downloader'];

  Future<String> getServiceLog(String service, {int lines = 100}) async {
    try {
      final r = await http.get(
        Uri.parse('$_base/api/logs/$service?lines=$lines'),
        headers: _authJson(),
      ).timeout(const Duration(seconds: 10));
      if (r.statusCode == 200) return r.body;
    } catch (e) { return '(Error: $e)'; }
    return '(Log no disponible)';
  }

  Future<String> getServiceErrorLog(String service, {int lines = 50}) async {
    try {
      final r = await http.get(
        Uri.parse('$_base/api/logs/$service/errors?lines=$lines'),
        headers: _authJson(),
      ).timeout(const Duration(seconds: 10));
      if (r.statusCode == 200) return r.body;
    } catch (e) { return '(Error: $e)'; }
    return '(Log de errores no disponible)';
  }

  Future<String> getLiveLogSnapshot() async {
    try {
      final r = await http.get(
        Uri.parse('$_base/api/logs/live'),
        headers: _authJson(),
      ).timeout(const Duration(seconds: 6));
      if (r.statusCode == 200) return r.body;
    } catch (e) { return '(Live log no disponible: $e)'; }
    return '(Live log no disponible)';
  }

  // ── Catalog Preview (FIX 6) ──────────────────────────────────────────────

  /// Genera preview baja fidelidad con marca de agua para catálogo.
  /// Si el backend no tiene endpoint dedicado, devuelve la URL normal.
  Future<Map<String, dynamic>> generateCatalogPreview({
    required String designId,
  }) async {
    try {
      final r = await http.post(
        Uri.parse('$_base/api/designs/$designId/catalog-preview'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({'design_id': designId, 'watermark': true, 'quality': 'low'}),
      ).timeout(const Duration(seconds: 15));
      if (r.statusCode == 200) return jsonDecode(r.body);
      // Fallback: URL normal si no existe endpoint dedicado
      return {'preview_url': designImageUrl(designId), 'watermarked': false};
    } catch (_) {
      return {'preview_url': designImageUrl(designId), 'watermarked': false};
    }
  }

  // ── FIX brecha-2: Tech Pack endpoints ─────────────────────────────────

  /// URL directa al SVG de paleta de colores Pantone TPX.
  String colorProfileSvgUrl(String svgPath) => '$_base/api/designs/file/$svgPath';

  /// URL directa al Print SVG de serigrafía.
  String printSvgUrl(String svgPath) => '$_base/api/designs/file/$svgPath';

  /// Llama al GenreRouter para obtener el bloque literario de un análisis.
  Future<Map<String, dynamic>?> routeGenre({
    required String genero,
    List<String> temas = const [],
    String mood = '',
    String epoca = '',
    String titulo = '',
    String autor = '',
  }) async {
    try {
      final r = await http.post(
        Uri.parse('$_base/api/skills/genre/route'),
        headers: {'Content-Type': 'application/json'},
        body: jsonEncode({
          'genero': genero,
          'temas': temas,
          'mood': mood,
          'epoca': epoca,
          'titulo': titulo,
          'autor': autor,
        }),
      ).timeout(const Duration(seconds: 10));
      if (r.statusCode == 200) return jsonDecode(r.body) as Map<String, dynamic>;
      return null;
    } catch (_) {
      return null;
    }
  }

  /// Lista los 5 bloques literarios de la Matriz Dinámica de Géneros.
  Future<List<Map<String, dynamic>>> getGenreBlocks() async {
    try {
      final r = await http.get(Uri.parse('$_base/api/skills/genre/blocks'))
          .timeout(const Duration(seconds: 10));
      if (r.statusCode != 200) return [];
      final data = jsonDecode(r.body);
      return List<Map<String, dynamic>>.from(data['blocks'] ?? []);
    } catch (_) {
      return [];
    }
  }

  // ── Knowledge Backup/Restore ───────────────────────────────────────────────

  Future<Map<String, dynamic>> knowledgeStatus() async {
    final r = await http.get(
      Uri.parse('$_base/api/knowledge/status'),
      headers: _authJson(),
    ).timeout(const Duration(seconds: 15));
    if (r.statusCode != 200) throw Exception('Error ${r.statusCode}');
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  Future<List<Map<String, dynamic>>> listKnowledgeBackups() async {
    final r = await http.get(
      Uri.parse('$_base/api/knowledge/backups'),
      headers: _authJson(),
    ).timeout(const Duration(seconds: 15));
    if (r.statusCode != 200) throw Exception('Error ${r.statusCode}');
    final data = jsonDecode(r.body);
    return List<Map<String, dynamic>>.from(data['backups'] ?? []);
  }

  Future<Map<String, dynamic>> createKnowledgeBackup({String label = 'manual'}) async {
    final r = await http.post(
      Uri.parse('$_base/api/knowledge/backups'),
      headers: _authJson(),
      body: jsonEncode({'label': label}),
    ).timeout(const Duration(seconds: 120));
    if (r.statusCode != 200) throw Exception('Error ${r.statusCode}: ${r.body}');
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> restoreKnowledgeBackup({
    required String filename,
    String mode = 'merge',
  }) async {
    final r = await http.post(
      Uri.parse('$_base/api/knowledge/restore'),
      headers: _authJson(),
      body: jsonEncode({'filename': filename, 'mode': mode}),
    ).timeout(const Duration(seconds: 120));
    if (r.statusCode != 200) throw Exception('Error ${r.statusCode}: ${r.body}');
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> uploadAndRestoreKnowledge({
    required String filename,
    required List<int> bytes,
    String mode = 'merge',
  }) async {
    final uri = Uri.parse('$_base/api/knowledge/restore/upload?mode=$mode');
    final req = http.MultipartRequest('POST', uri);
    req.files.add(http.MultipartFile.fromBytes(
      'file', bytes, filename: filename,
      contentType: MediaType('application', 'zip'),
    ));
    final streamed = await req.send().timeout(const Duration(seconds: 180));
    final r = await http.Response.fromStream(streamed);
    if (r.statusCode != 200) throw Exception('Error ${r.statusCode}: ${r.body}');
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  Future<void> deleteKnowledgeBackup(String filename) async {
    final r = await http.delete(
      Uri.parse('$_base/api/knowledge/backups/$filename'),
      headers: _authJson(),
    ).timeout(const Duration(seconds: 15));
    if (r.statusCode != 200) throw Exception('Error ${r.statusCode}');
  }

  // ── Admin ──────────────────────────────────────────────────────────────

  Future<List<Map<String, dynamic>>> adminListUsers() async {
    final r = await http.get(
      Uri.parse('$_base/api/admin/users'),
      headers: _authJson(),
    ).timeout(const Duration(seconds: 15));
    if (r.statusCode >= 400) throw Exception('Error listando usuarios (${r.statusCode})');
    return List<Map<String, dynamic>>.from(jsonDecode(r.body) as List);
  }

  Future<Map<String, dynamic>> adminCreateUser({
    required String email,
    required String password,
    String role = 'user',
  }) async {
    final r = await http.post(
      Uri.parse('$_base/api/admin/users'),
      headers: _authJson(),
      body: jsonEncode({'email': email, 'password': password, 'role': role}),
    ).timeout(const Duration(seconds: 15));
    final body = jsonDecode(r.body);
    if (r.statusCode >= 400) {
      throw Exception((body is Map ? body['detail'] : null) ?? 'Error creando usuario (${r.statusCode})');
    }
    return body as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> adminUpdateUser(
    String userId, {
    String? role,
    bool? isActive,
    String? password,
  }) async {
    final body = <String, dynamic>{};
    if (role != null)      body['role']      = role;
    if (isActive != null)  body['is_active'] = isActive;
    if (password != null)  body['password']  = password;
    final r = await http.patch(
      Uri.parse('$_base/api/admin/users/$userId'),
      headers: _authJson(),
      body: jsonEncode(body),
    ).timeout(const Duration(seconds: 15));
    final parsed = jsonDecode(r.body);
    if (r.statusCode >= 400) {
      throw Exception((parsed is Map ? parsed['detail'] : null) ?? 'Error actualizando usuario (${r.statusCode})');
    }
    return parsed as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> adminGetSettings() async {
    final r = await http.get(
      Uri.parse('$_base/api/admin/settings'),
      headers: _authJson(),
    ).timeout(const Duration(seconds: 15));
    if (r.statusCode >= 400) throw Exception('Error obteniendo configuración (${r.statusCode})');
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> adminUpdateSettings({
    bool? registrationEnabled,
    bool? loginEnabled,
  }) async {
    final body = <String, dynamic>{};
    if (registrationEnabled != null) body['registration_enabled'] = registrationEnabled;
    if (loginEnabled != null)        body['login_enabled']        = loginEnabled;
    final r = await http.patch(
      Uri.parse('$_base/api/admin/settings'),
      headers: _authJson(),
      body: jsonEncode(body),
    ).timeout(const Duration(seconds: 15));
    if (r.statusCode >= 400) throw Exception('Error actualizando configuración (${r.statusCode})');
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

}

