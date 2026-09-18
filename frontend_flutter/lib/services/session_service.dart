// ── SessionService v30 ─────────────────────────────────────────────────────────
// CAMBIOS v30:
//   - Sesión con TTL de 15 minutos desde última actividad
//   - Heartbeat cada 60s para mantener sesión activa mientras la app está abierta
//   - Al expirar: limpieza ordenada + notificación al usuario
//   - Si la app se cierra y reabre: verifica si la sesión sigue viva (< 15 min)
//   - Muestra sesión activa en la UI (nombre + tiempo restante)

import 'dart:async';
import 'dart:convert';
import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

const _kSessionTtlMinutes = 15;

class StudioSession extends ChangeNotifier {
  // ── Keys de almacenamiento ──────────────────────────────────────────────
  static const _kBookId        = 'session_book_id';
  static const _kBookFilename  = 'session_book_filename';
  static const _kBookBytes     = 'session_book_bytes';
  static const _kIdeas         = 'session_ideas';
  static const _kSelectedIdeas = 'session_selected_ideas';
  static const _kGarment       = 'session_garment';
  static const _kStyle         = 'session_style';
  static const _kBrief         = 'session_brief';
  static const _kTrend         = 'session_trend';
  static const _kLearnedStyle  = 'session_learned_style';
  static const _kLastDesignId  = 'session_last_design_id';
  static const _kLastImageUrl  = 'session_last_image_url';
  static const _kLastIdeaIdx   = 'session_last_idea_index';
  static const _kIdeaHistory   = 'session_idea_history';
  static const _kLastActivity  = 'session_last_activity';  // TTL
  static const _kSessionName   = 'session_name';           // nombre visible

  // ── Estado del libro ────────────────────────────────────────────────────
  String? bookId;
  String? bookFilename;
  int?    bookBytes;

  // ── Ideas ───────────────────────────────────────────────────────────────
  List<Map<String, dynamic>> ideas         = [];
  Set<String>                selectedIdeaNames = {};
  List<Map<String, dynamic>> ideaHistory   = [];

  // ── Preferencias ────────────────────────────────────────────────────────
  String  garment = 'tshirt';
  String  style   = 'lineart';
  String  brief   = '';
  String? selectedTrend;
  String? learnedStyleId;

  // ── Última generación ───────────────────────────────────────────────────
  String? lastDesignId;
  String? lastImageUrl;
  int?    lastIdeaIndex;

  // ── Sesión / TTL ────────────────────────────────────────────────────────
  DateTime? _lastActivity;
  String    _sessionName   = '';
  bool      _sessionActive = false;
  Timer?    _heartbeatTimer;
  Timer?    _ttlCheckTimer;

  bool get hasBook       => bookId != null;
  bool get hasIdeas      => ideas.isNotEmpty;
  bool get sessionActive => _sessionActive;
  String get sessionName => _sessionName;

  /// Tiempo restante de la sesión (null si no hay sesión activa)
  Duration? get sessionTimeLeft {
    if (_lastActivity == null || !_sessionActive) return null;
    final expires = _lastActivity!.add(const Duration(minutes: _kSessionTtlMinutes));
    final left    = expires.difference(DateTime.now());
    return left.isNegative ? Duration.zero : left;
  }

  String get sessionTimeLeftString {
    final left = sessionTimeLeft;
    if (left == null) return '';
    final m = left.inMinutes;
    final s = left.inSeconds % 60;
    return '${m}m ${s.toString().padLeft(2, '0')}s';
  }

  // ── Inicialización ──────────────────────────────────────────────────────
  Future<void> loadFromDisk() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      bookId         = prefs.getString(_kBookId);
      bookFilename   = prefs.getString(_kBookFilename);
      bookBytes      = prefs.getInt(_kBookBytes);
      garment        = prefs.getString(_kGarment)       ?? 'tshirt';
      style          = prefs.getString(_kStyle)         ?? 'lineart';
      brief          = prefs.getString(_kBrief)         ?? '';
      selectedTrend  = prefs.getString(_kTrend);
      learnedStyleId = prefs.getString(_kLearnedStyle);
      lastDesignId   = prefs.getString(_kLastDesignId);
      lastImageUrl   = prefs.getString(_kLastImageUrl);
      lastIdeaIndex  = prefs.getInt(_kLastIdeaIdx);
      _sessionName   = prefs.getString(_kSessionName) ?? '';

      final lastActStr = prefs.getString(_kLastActivity);
      if (lastActStr != null) {
        _lastActivity = DateTime.tryParse(lastActStr);
      }

      final ideasJson = prefs.getString(_kIdeas);
      if (ideasJson != null) {
        ideas = List<Map<String, dynamic>>.from(jsonDecode(ideasJson));
      }
      final selJson = prefs.getStringList(_kSelectedIdeas);
      if (selJson != null) {
        selectedIdeaNames = selJson.toSet();
      }
      final histJson = prefs.getString(_kIdeaHistory);
      if (histJson != null) {
        ideaHistory = List<Map<String, dynamic>>.from(jsonDecode(histJson));
      }

      // ── Verificar si la sesión guardada sigue viva ──────────────────────
      if (bookId != null && _lastActivity != null) {
        final age = DateTime.now().difference(_lastActivity!);
        if (age.inMinutes < _kSessionTtlMinutes) {
          _sessionActive = true;
          _startTimers();
        } else {
          // Sesión expiró mientras la app estaba cerrada → limpiar
          await _expireSession(notify: false);
        }
      }

      notifyListeners();
    } catch (_) {}
  }

  // ── Timers ──────────────────────────────────────────────────────────────

  void _startTimers() {
    _heartbeatTimer?.cancel();
    _ttlCheckTimer?.cancel();

    // Heartbeat: renueva lastActivity cada 60s mientras la app está abierta
    _heartbeatTimer = Timer.periodic(const Duration(seconds: 60), (_) {
      if (_sessionActive) _touch();
    });

    // TTL check: verifica expiración cada 30s
    _ttlCheckTimer = Timer.periodic(const Duration(seconds: 30), (_) async {
      if (!_sessionActive) return;
      final left = sessionTimeLeft;
      if (left != null && left == Duration.zero) {
        await _expireSession(notify: true);
      }
      notifyListeners(); // actualiza el contador en la UI
    });
  }

  void _stopTimers() {
    _heartbeatTimer?.cancel();
    _ttlCheckTimer?.cancel();
    _heartbeatTimer = null;
    _ttlCheckTimer  = null;
  }

  /// Actualiza la última actividad (toca la sesión)
  void _touch() {
    _lastActivity = DateTime.now();
    _persistActivity();
  }

  Future<void> _persistActivity() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_kLastActivity, _lastActivity!.toIso8601String());
    } catch (_) {}
  }

  /// Expira la sesión limpiamente
  Future<void> _expireSession({required bool notify}) async {
    _sessionActive = false;
    _stopTimers();
    bookId        = null;
    bookFilename  = null;
    bookBytes     = null;
    ideas         = [];
    selectedIdeaNames = {};
    garment       = 'tshirt';
    style         = 'lineart';
    brief         = '';
    selectedTrend = null;
    learnedStyleId = null;
    lastDesignId  = null;
    lastImageUrl  = null;
    lastIdeaIndex = null;
    _lastActivity = null;
    _sessionName  = '';
    await _clearDisk();
    if (notify) notifyListeners();
  }

  // ── API pública ─────────────────────────────────────────────────────────

  void saveBook({
    required String id,
    required String filename,
    required int bytes,
    required List<Map<String, dynamic>> bookIdeas,
  }) {
    bookId       = id;
    bookFilename = filename;
    bookBytes    = bytes;
    ideas        = List.from(bookIdeas);
    _sessionActive = true;
    _lastActivity  = DateTime.now();
    // Nombre de sesión: título del libro (sin extensión)
    _sessionName = filename.replaceAll(RegExp(r'\.[^.]+$'), '');

    // Historial global (sin duplicados)
    final existingNames = ideaHistory.map((i) => i['nombre'] as String?).toSet();
    final newIdeas = bookIdeas.where((i) => !existingNames.contains(i['nombre']));
    for (final idea in newIdeas) {
      ideaHistory.add({
        ...idea,
        '_source_book': filename,
        '_added_at': DateTime.now().toIso8601String(),
      });
    }

    _startTimers();
    notifyListeners();
    _persist();
  }

  void saveSelections({
    String? garmentVal,
    String? styleVal,
    String? briefVal,
    String? trendVal,
    String? learnedStyleVal,
  }) {
    if (garmentVal != null)      garment        = garmentVal;
    if (styleVal != null)        style          = styleVal;
    if (briefVal != null)        brief          = briefVal;
    if (trendVal != null)        selectedTrend  = trendVal;
    if (learnedStyleVal != null) learnedStyleId = learnedStyleVal;
    _touch();
    notifyListeners();
    _persist();
  }

  void saveLastGeneration({
    required String designId,
    required String? imageUrl,
    required int ideaIndex,
  }) {
    lastDesignId  = designId;
    lastImageUrl  = imageUrl;
    lastIdeaIndex = ideaIndex;
    _touch();
    notifyListeners();
    _persist();
  }

  void markActivity() {
    if (_sessionActive) _touch();
  }

  void toggleIdeaSelected(String name) {
    if (selectedIdeaNames.contains(name)) {
      selectedIdeaNames.remove(name);
    } else {
      selectedIdeaNames.add(name);
    }
    notifyListeners();
    _persist();
  }

  void clearLastGeneration() {
    lastDesignId  = null;
    lastImageUrl  = null;
    lastIdeaIndex = null;
    notifyListeners();
    _persist();
  }

  Future<void> endSession() => _expireSession(notify: true);

  void reset() {
    _expireSession(notify: true);
  }

  void removeFromHistory(String nombre) {
    ideaHistory.removeWhere((i) => i['nombre'] == nombre);
    notifyListeners();
    _persist();
  }

  void clearHistory() {
    ideaHistory.clear();
    notifyListeners();
    _persist();
  }

  // ── Persistencia ────────────────────────────────────────────────────────

  Future<void> _persist() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      if (bookId != null)       await prefs.setString(_kBookId,       bookId!);
      if (bookFilename != null)  await prefs.setString(_kBookFilename, bookFilename!);
      if (bookBytes != null)     await prefs.setInt(_kBookBytes,       bookBytes!);
      await prefs.setString(_kGarment, garment);
      await prefs.setString(_kStyle,   style);
      await prefs.setString(_kBrief,   brief);
      await prefs.setString(_kSessionName, _sessionName);
      if (selectedTrend  != null) await prefs.setString(_kTrend,        selectedTrend!);
      if (learnedStyleId != null) await prefs.setString(_kLearnedStyle, learnedStyleId!);
      if (lastDesignId   != null) await prefs.setString(_kLastDesignId,  lastDesignId!);
      if (lastImageUrl   != null) await prefs.setString(_kLastImageUrl,  lastImageUrl!);
      if (lastIdeaIndex  != null) await prefs.setInt(_kLastIdeaIdx,      lastIdeaIndex!);
      if (_lastActivity  != null) await prefs.setString(_kLastActivity,  _lastActivity!.toIso8601String());
      await prefs.setString(_kIdeas,       jsonEncode(ideas));
      await prefs.setStringList(_kSelectedIdeas, selectedIdeaNames.toList());
      await prefs.setString(_kIdeaHistory, jsonEncode(ideaHistory));
    } catch (_) {}
  }

  Future<void> _clearDisk() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      for (final k in [
        _kBookId, _kBookFilename, _kBookBytes, _kIdeas, _kSelectedIdeas,
        _kGarment, _kStyle, _kBrief, _kTrend, _kLearnedStyle,
        _kLastDesignId, _kLastImageUrl, _kLastIdeaIdx,
        _kLastActivity, _kSessionName,
      ]) {
        await prefs.remove(k);
      }
    } catch (_) {}
  }

  @override
  void dispose() {
    _stopTimers();
    super.dispose();
  }
}
