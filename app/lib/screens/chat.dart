import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../engine.dart';
import '../format.dart';
import '../ui/theme.dart';

/// Everything sent between phone and laptop, as a chat: mine on the right, the laptop's on the left.
class ChatScreen extends StatefulWidget {
  const ChatScreen({super.key, required this.engine, this.initialText});
  final Engine engine;

  /// Text shared to the app (Share → still), put in the box.
  final String? initialText;

  @override
  State<ChatScreen> createState() => _ChatScreenState();
}

class _ChatScreenState extends State<ChatScreen> {
  late final TextEditingController _text = TextEditingController(text: widget.initialText ?? '');
  List<ChatItem> _items = const [];
  List<Outgoing> _outbox = const [];
  Timer? _timer;
  bool _loaded = false;
  bool _sending = false;
  String? _msg;

  static const _dim = TextStyle(fontSize: 11, color: Mono.dim, letterSpacing: 0.4);

  @override
  void initState() {
    super.initState();
    _refresh();
    _timer = Timer.periodic(const Duration(seconds: 1), (_) => _refresh());
    _text.addListener(() => setState(() {}));
  }

  @override
  void dispose() {
    _timer?.cancel();
    _text.dispose();
    super.dispose();
  }

  Future<void> _refresh() async {
    final List<ChatItem> items;
    final List<Outgoing> outbox;
    try {
      items = await widget.engine.chat();
      outbox = await widget.engine.outbox();
    } catch (_) {
      return; // the next tick tries again
    }
    String look(List<ChatItem> c, List<Outgoing> o) =>
        '${[for (final i in c) '${i.id}${i.received}']} ${[for (final i in o) '${i.id}${i.percent}${i.error}']}';
    if (!mounted || (_loaded && look(items, outbox) == look(_items, _outbox))) return;
    setState(() {
      _items = items;
      _outbox = outbox;
      _loaded = true;
    });
  }

  /// Runs one send; the text stays in the box unless it went out.
  Future<void> _submit(Future<CommandResult> Function(String text) call, {String? done}) async {
    final text = _text.text.trim();
    if (text.isEmpty || _sending) return;
    setState(() {
      _sending = true;
      _msg = null;
    });
    String? error;
    try {
      final r = await call(text);
      error = r.error ?? (r.offline && !r.waits ? 'laptop offline' : null);
    } catch (e) {
      error = '$e';
    }
    await _refresh();
    if (!mounted) return;
    if (error == null && _text.text.trim() == text) _text.clear();
    setState(() {
      _sending = false;
      _msg = error == null ? done : 'not sent: $error';
    });
  }

  Future<void> _open(ChatItem i) async {
    final ok = await widget.engine.chatOpen(i.id);
    if (!ok && mounted) setState(() => _msg = 'nothing on this phone can open it, or it was deleted');
  }

  Future<void> _copy(ChatItem i) async {
    await Clipboard.setData(ClipboardData(text: i.body));
    if (mounted) setState(() => _msg = 'copied');
  }

  Future<void> _removeItem(ChatItem i) async {
    await widget.engine.chatRemove(i.id);
    await _refresh();
  }

  Future<void> _removeOutgoing(String id) async {
    await widget.engine.outboxRemove(id);
    await _refresh();
  }

  static String _size(int n) => n < 1000 ? '$n B' : n < 1000000 ? '${(n / 1000).round()} KB' : '${(n / 1000000).toStringAsFixed(1)} MB';

  String _when(DateTime t) {
    final now = DateTime.now();
    return DateUtils.isSameDay(t, now) ? hhmm(t) : '${t.day}/${t.month} ${hhmm(t)}';
  }

  Widget _bubble({required Key key, required bool mine, required Widget child, required List<Widget> foot}) => Align(
        key: key,
        alignment: mine ? Alignment.centerRight : Alignment.centerLeft,
        child: Container(
          constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * 0.78),
          margin: const EdgeInsets.symmetric(vertical: 5),
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 4),
          decoration: BoxDecoration(color: mine ? Mono.cell : Mono.black, border: Border.all(color: Mono.border)),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            child,
            Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: 4, children: foot),
          ]),
        ),
      );

  Widget _action(String key, String label, VoidCallback onTap) => TextButton(
        key: Key(key),
        style: const ButtonStyle(
          padding: WidgetStatePropertyAll(EdgeInsets.symmetric(horizontal: 8)),
          minimumSize: WidgetStatePropertyAll(Size(44, 40)),
        ),
        onPressed: onTap,
        child: Text(label),
      );

  Widget _item(ChatItem i) => _bubble(
        key: Key('chat-${i.id}'),
        mine: i.mine,
        child: Text(i.file ? '${i.body}  ${_size(i.size)}' : i.body, style: const TextStyle(color: Mono.text, height: 1.4)),
        foot: [
          Text('${_when(i.at)}${i.mine ? (i.received ? ' · received' : ' · waiting') : ''}', style: _dim),
          if (i.canOpen || i.isLink) _action('open-${i.id}', 'open', () => _open(i)),
          if (!i.file) _action('copy-${i.id}', 'copy', () => _copy(i)),
          _action('remove-${i.id}', '×', () => _removeItem(i)),
        ],
      );

  Widget _going(Outgoing o) => _bubble(
        key: Key('outgoing-${o.id}'),
        mine: true,
        child: Text(o.name, style: const TextStyle(color: Mono.mid)),
        foot: [
          Text(o.error ?? 'sending ${o.percent}%', style: _dim),
          _action('outgoing-remove-${o.id}', o.error == null ? 'cancel' : 'remove', () => _removeOutgoing(o.id)),
        ],
      );

  @override
  Widget build(BuildContext context) {
    final rows = [..._items.map(_item), ..._outbox.map(_going)].reversed.toList();
    const border = OutlineInputBorder(borderRadius: BorderRadius.zero, borderSide: BorderSide(color: Mono.border));
    return Column(children: [
      const Padding(
        padding: EdgeInsets.fromLTRB(24, 20, 24, 8),
        child: Row(children: [Text('❯ chat', style: _dim), Spacer(), Text('phone ↔ laptop', style: _dim)]),
      ),
      Expanded(
        child: rows.isEmpty
            ? Center(
                child: Text(_loaded ? 'nothing yet: write below, or share\na photo to "Send to laptop"' : '',
                    textAlign: TextAlign.center, style: const TextStyle(color: Mono.dim, height: 1.6)))
            : ListView.builder(
                reverse: true, // opens at, and stays with, the newest
                padding: const EdgeInsets.symmetric(horizontal: 24),
                itemCount: rows.length,
                itemBuilder: (_, i) => rows[i],
              ),
      ),
      if (_msg != null)
        Padding(padding: const EdgeInsets.fromLTRB(24, 6, 24, 0), child: Text(_msg!, style: const TextStyle(color: Mono.white, fontSize: 12))),
      if (_text.text.trim().isNotEmpty)
        Align(
          alignment: Alignment.centerRight,
          child: Padding(
            padding: const EdgeInsets.only(right: 16),
            child: TextButton(
              key: const Key('save-later'),
              onPressed: _sending
                  ? null
                  : () => _submit((t) => widget.engine.command('later_add', {'text': t}), done: 'saved for later on the laptop'),
              child: const Text('save for later'),
            ),
          ),
        ),
      Padding(
        padding: const EdgeInsets.fromLTRB(24, 6, 24, 14),
        child: Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
          SizedBox(
            width: 48,
            height: 48,
            child: OutlinedButton(
              key: const Key('chat-pick'),
              style: const ButtonStyle(padding: WidgetStatePropertyAll(EdgeInsets.zero)),
              onPressed: () => widget.engine.chatPick(),
              child: const Icon(Icons.add, size: 20, semanticLabel: 'send files'),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: TextField(
              key: const Key('send-text'),
              controller: _text,
              minLines: 1,
              maxLines: 5,
              maxLength: 10000,
              style: const TextStyle(color: Mono.text, fontSize: 13),
              decoration: const InputDecoration(
                hintText: 'message',
                hintStyle: TextStyle(color: Mono.dim),
                counterText: '',
                contentPadding: EdgeInsets.symmetric(horizontal: 12, vertical: 15),
                enabledBorder: border,
                focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.zero, borderSide: BorderSide(color: Mono.white)),
              ),
            ),
          ),
          const SizedBox(width: 8),
          SizedBox(
            width: 48,
            height: 48,
            child: FilledButton(
              key: const Key('send'),
              style: const ButtonStyle(padding: WidgetStatePropertyAll(EdgeInsets.zero)),
              onPressed: _sending || _text.text.trim().isEmpty ? null : () => _submit(widget.engine.sendText),
              child: const Icon(Icons.arrow_upward, size: 20, semanticLabel: 'send'),
            ),
          ),
        ]),
      ),
    ]);
  }
}
