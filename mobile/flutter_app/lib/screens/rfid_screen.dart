import 'package:flutter/material.dart';
import '../models/models.dart';
import '../services/api_service.dart';

class RfidScreen extends StatelessWidget {
  final List<DeviceModel> devices;
  final String? initialDeviceId;

  const RfidScreen({
    super.key,
    required this.devices,
    this.initialDeviceId,
  });

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFF0B0F19),
      appBar: AppBar(
        backgroundColor: const Color(0xFF131B2E),
        elevation: 0,
        title: const Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'RFID Terminals & Cards',
              style: TextStyle(fontSize: 17, fontWeight: FontWeight.w800, color: Colors.white),
            ),
            Text(
              'Policy Control • Cloud Watermarker • Tap Logs',
              style: TextStyle(fontSize: 11, color: Color(0xFF38BDF8)),
            ),
          ],
        ),
      ),
      body: Padding(
        padding: const EdgeInsets.all(16),
        child: RfidManagementPanel(
          devices: devices,
          initialDeviceId: initialDeviceId,
        ),
      ),
    );
  }
}

class RfidManagementPanel extends StatefulWidget {
  final List<DeviceModel> devices;
  final String? initialDeviceId;

  const RfidManagementPanel({
    super.key,
    required this.devices,
    this.initialDeviceId,
  });

  @override
  State<RfidManagementPanel> createState() => _RfidManagementPanelState();
}

class _RfidManagementPanelState extends State<RfidManagementPanel> {
  final _api = ApiService();
  int _subTab = 0; // 0: Cards, 1: Policy & Watermark, 2: Tap Logs
  String? _selectedDeviceId;
  bool _loading = false;

  List<RfidCardModel> _cards = [];
  List<RfidLogModel> _logs = [];
  final _searchCtrl = TextEditingController();

  // Policy state
  String _cardPolicy = 'VENDOR_ONLY';
  final _prefixCtrl = TextEditingController(text: 'GTECH');
  bool _savingPolicy = false;

  // Watermarker Queue state
  int _watermarkCount = 10;
  final _clientCodeCtrl = TextEditingController(text: 'USR');
  final _dailyLimitCtrl = TextEditingController(text: '1');
  Map<String, dynamic> _queueStatus = {'active': false};
  bool _startingQueue = false;

  @override
  void initState() {
    super.initState();
    if (widget.initialDeviceId != null) {
      _selectedDeviceId = widget.initialDeviceId;
    } else if (widget.devices.isNotEmpty) {
      final rfidDev = widget.devices.firstWhere(
        (d) => d.deviceId.toUpperCase().contains('RFID'),
        orElse: () => widget.devices.first,
      );
      _selectedDeviceId = rfidDev.deviceId;
    }
    _loadAll();
  }

  @override
  void dispose() {
    _searchCtrl.dispose();
    _prefixCtrl.dispose();
    _clientCodeCtrl.dispose();
    _dailyLimitCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadAll() async {
    setState(() => _loading = true);
    try {
      final cards = await _api.getRfidCards(
        deviceId: _selectedDeviceId,
        search: _searchCtrl.text,
      );
      final logs = await _api.getRfidReports(
        deviceId: _selectedDeviceId,
        search: _searchCtrl.text,
      );
      Map<String, dynamic> policy = {'card_policy': 'VENDOR_ONLY', 'vendor_prefix': 'GTECH'};
      Map<String, dynamic> queue = {'active': false};
      if (_selectedDeviceId != null && _selectedDeviceId!.isNotEmpty) {
        policy = await _api.getRfidPolicy(_selectedDeviceId!);
        queue = await _api.getRfidEnrollQueue(_selectedDeviceId!);
      }
      if (!mounted) return;
      setState(() {
        _cards = cards;
        _logs = logs;
        _cardPolicy = policy['card_policy']?.toString() ?? 'VENDOR_ONLY';
        _prefixCtrl.text = policy['vendor_prefix']?.toString() ?? 'GTECH';
        _queueStatus = queue;
      });
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _savePolicy() async {
    if (_selectedDeviceId == null) return;
    setState(() => _savingPolicy = true);
    try {
      final ok = await _api.updateRfidPolicy(
        _selectedDeviceId!,
        _cardPolicy,
        vendorPrefix: _prefixCtrl.text.trim().isEmpty ? 'GTECH' : _prefixCtrl.text.trim(),
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(ok
              ? 'Policy updated to $_cardPolicy for $_selectedDeviceId'
              : 'Failed to update policy'),
          backgroundColor: ok ? const Color(0xFF10B981) : Colors.red,
        ),
      );
    } finally {
      if (mounted) setState(() => _savingPolicy = false);
    }
  }

  Future<void> _startWatermarkQueue() async {
    if (_selectedDeviceId == null) return;
    setState(() => _startingQueue = true);
    try {
      await _api.startRfidEnrollQueue(
        _selectedDeviceId!,
        count: _watermarkCount,
        vendorPrefix: _prefixCtrl.text.trim().isEmpty ? 'GTECH' : _prefixCtrl.text.trim(),
        clientCode: _clientCodeCtrl.text.trim().isEmpty ? 'USR' : _clientCodeCtrl.text.trim(),
        dailyLimit: int.tryParse(_dailyLimitCtrl.text.trim()) ?? 1,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('Cloud Watermarker started for $_watermarkCount cards on $_selectedDeviceId! Tap cards on reader.'),
          backgroundColor: const Color(0xFF10B981),
        ),
      );
      await _loadAll();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Error: $e'), backgroundColor: Colors.red),
      );
    } finally {
      if (mounted) setState(() => _startingQueue = false);
    }
  }

  Future<void> _cancelWatermarkQueue() async {
    if (_selectedDeviceId == null) return;
    await _api.cancelRfidEnrollQueue(_selectedDeviceId!);
    await _loadAll();
  }

  void _showAddCardDialog() {
    final uidCtrl = TextEditingController();
    final nameCtrl = TextEditingController();
    final deptCtrl = TextEditingController();
    final limitCtrl = TextEditingController(text: '1');
    bool submitting = false;

    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: const Color(0xFF131B2E),
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setModalState) => Padding(
          padding: EdgeInsets.only(
            left: 20,
            right: 20,
            top: 20,
            bottom: MediaQuery.of(ctx).viewInsets.bottom + 20,
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text(
                'Add Authorized RFID Card',
                style: TextStyle(color: Colors.white, fontSize: 18, fontWeight: FontWeight.w800),
              ),
              const SizedBox(height: 14),
              _darkField(uidCtrl, 'Card UID (e.g. A3A2A739)'),
              const SizedBox(height: 10),
              _darkField(nameCtrl, 'Cardholder Name'),
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(child: _darkField(deptCtrl, 'Department / Notes')),
                  const SizedBox(width: 10),
                  SizedBox(
                    width: 110,
                    child: _darkField(limitCtrl, 'Daily Limit', keyboardType: TextInputType.number),
                  ),
                ],
              ),
              const SizedBox(height: 16),
              SizedBox(
                height: 46,
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFF0284C7),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                  ),
                  onPressed: submitting
                      ? null
                      : () async {
                          if (uidCtrl.text.trim().isEmpty || nameCtrl.text.trim().isEmpty) return;
                          setModalState(() => submitting = true);
                          try {
                            final dev = widget.devices.cast<DeviceModel?>().firstWhere(
                                  (d) => d?.deviceId == _selectedDeviceId,
                                  orElse: () => null,
                                );
                            await _api.createRfidCard(
                              cardUid: uidCtrl.text.trim(),
                              username: nameCtrl.text.trim(),
                              department: deptCtrl.text.trim(),
                              dailyLimit: int.tryParse(limitCtrl.text.trim()) ?? 1,
                              deviceId: dev?.id,
                              clientId: dev?.clientId,
                            );
                            if (!ctx.mounted) return;
                            Navigator.pop(ctx);
                            await _loadAll();
                          } catch (e) {
                            setModalState(() => submitting = false);
                            if (!ctx.mounted) return;
                            ScaffoldMessenger.of(ctx).showSnackBar(
                              SnackBar(content: Text('$e'), backgroundColor: Colors.red),
                            );
                          }
                        },
                  child: submitting
                      ? const SizedBox(
                          width: 20,
                          height: 20,
                          child: CircularProgressIndicator(color: Colors.white, strokeWidth: 2),
                        )
                      : const Text('Save RFID Card', style: TextStyle(fontWeight: FontWeight.w700)),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _darkField(TextEditingController ctrl, String label, {TextInputType? keyboardType}) {
    return TextField(
      controller: ctrl,
      keyboardType: keyboardType,
      style: const TextStyle(color: Colors.white),
      decoration: InputDecoration(
        labelText: label,
        labelStyle: const TextStyle(color: Colors.white70, fontSize: 13),
        filled: true,
        fillColor: const Color(0xFF0B0F19),
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
        contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 12),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // Machine Selector + Refresh
        Row(
          children: [
            Expanded(
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 12),
                decoration: BoxDecoration(
                  color: const Color(0xFF131B2E),
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: Colors.white.withValues(alpha: 0.1)),
                ),
                child: DropdownButtonHideUnderline(
                  child: DropdownButton<String>(
                    value: widget.devices.any((d) => d.deviceId == _selectedDeviceId) ? _selectedDeviceId : null,
                    hint: const Text('All RFID Machines', style: TextStyle(color: Colors.white70)),
                    dropdownColor: const Color(0xFF131B2E),
                    isExpanded: true,
                    style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600),
                    items: widget.devices.map((d) {
                      return DropdownMenuItem(
                        value: d.deviceId,
                        child: Text('${d.deviceId} (${d.clientName ?? d.name})', overflow: TextOverflow.ellipsis),
                      );
                    }).toList(),
                    onChanged: (val) {
                      setState(() => _selectedDeviceId = val);
                      _loadAll();
                    },
                  ),
                ),
              ),
            ),
            const SizedBox(width: 8),
            IconButton(
              onPressed: _loading ? null : _loadAll,
              icon: const Icon(Icons.refresh, color: Color(0xFF38BDF8)),
              style: IconButton.styleFrom(
                backgroundColor: const Color(0xFF131B2E),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),

        // Sub-tab Pills
        Container(
          padding: const EdgeInsets.all(4),
          decoration: BoxDecoration(
            color: const Color(0xFF131B2E),
            borderRadius: BorderRadius.circular(10),
          ),
          child: Row(
            children: [
              _subTabBtn(0, 'Cards (${_cards.length})'),
              _subTabBtn(1, 'Policy & Watermark'),
              _subTabBtn(2, 'Tap Logs'),
            ],
          ),
        ),
        const SizedBox(height: 12),

        if (_loading)
          const Padding(
            padding: EdgeInsets.all(32),
            child: Center(child: CircularProgressIndicator(color: Color(0xFF38BDF8))),
          )
        else ...[
          if (_subTab == 0) _buildCardsTab(),
          if (_subTab == 1) _buildPolicyAndWatermarkTab(),
          if (_subTab == 2) _buildLogsTab(),
        ],
      ],
    );
  }

  Widget _subTabBtn(int index, String label) {
    final active = _subTab == index;
    return Expanded(
      child: GestureDetector(
        onTap: () => setState(() => _subTab = index),
        child: Container(
          padding: const EdgeInsets.symmetric(vertical: 9),
          decoration: BoxDecoration(
            color: active ? const Color(0xFF0284C7) : Colors.transparent,
            borderRadius: BorderRadius.circular(8),
          ),
          child: Text(
            label,
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w700,
              color: active ? Colors.white : Colors.white60,
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildCardsTab() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            Expanded(
              child: TextField(
                controller: _searchCtrl,
                style: const TextStyle(color: Colors.white, fontSize: 13),
                onSubmitted: (_) => _loadAll(),
                decoration: InputDecoration(
                  hintText: 'Search UID or user...',
                  hintStyle: const TextStyle(color: Colors.white38),
                  prefixIcon: const Icon(Icons.search, color: Colors.white54, size: 18),
                  filled: true,
                  fillColor: const Color(0xFF131B2E),
                  contentPadding: const EdgeInsets.symmetric(vertical: 10),
                  border: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(10),
                    borderSide: BorderSide.none,
                  ),
                ),
              ),
            ),
            const SizedBox(width: 8),
            ElevatedButton.icon(
              onPressed: _showAddCardDialog,
              icon: const Icon(Icons.add, size: 18),
              label: const Text('Add Card'),
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF10B981),
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 12),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        if (_cards.isEmpty)
          Container(
            padding: const EdgeInsets.all(24),
            decoration: BoxDecoration(
              color: const Color(0xFF131B2E),
              borderRadius: BorderRadius.circular(12),
            ),
            child: const Text(
              'No RFID cards found for this selection.',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.white54),
            ),
          )
        else
          ..._cards.map((c) => Card(
                margin: const EdgeInsets.only(bottom: 10),
                child: Padding(
                  padding: const EdgeInsets.all(12),
                  child: Row(
                    children: [
                      Container(
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(
                          color: (c.isActive ? const Color(0xFF10B981) : Colors.red).withValues(alpha: 0.14),
                          borderRadius: BorderRadius.circular(10),
                        ),
                        child: Icon(
                          Icons.credit_card,
                          color: c.isActive ? const Color(0xFF10B981) : Colors.redAccent,
                        ),
                      ),
                      const SizedBox(width: 12),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              c.username,
                              style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: 14),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              'UID: ${c.cardUid} • Quota: ${c.usedToday}/${c.dailyLimit}',
                              style: const TextStyle(color: Color(0xFF38BDF8), fontSize: 12),
                            ),
                            if (c.department != null && c.department!.isNotEmpty)
                              Text(
                                c.department!,
                                style: const TextStyle(color: Colors.white54, fontSize: 11),
                              ),
                          ],
                        ),
                      ),
                      Switch(
                        value: c.isActive,
                        activeThumbColor: const Color(0xFF10B981),
                        onChanged: (val) async {
                          await _api.updateRfidCard(c.id, isActive: val);
                          await _loadAll();
                        },
                      ),
                      IconButton(
                        icon: const Icon(Icons.delete_outline, color: Colors.redAccent, size: 20),
                        onPressed: () async {
                          await _api.deleteRfidCard(c.id);
                          await _loadAll();
                        },
                      ),
                    ],
                  ),
                ),
              )),
      ],
    );
  }

  Widget _buildPolicyAndWatermarkTab() {
    final queueActive = _queueStatus['active'] == true;
    final completed = _queueStatus['completed'] ?? 0;
    final total = _queueStatus['total'] ?? 0;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // Card Acceptance Policy Card
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'Machine Card Acceptance Policy',
                  style: TextStyle(color: Colors.white, fontSize: 15, fontWeight: FontWeight.w800),
                ),
                const SizedBox(height: 4),
                const Text(
                  'Control whether only official watermarked G-TECH cards or any outside RFID card can vend.',
                  style: TextStyle(color: Colors.white60, fontSize: 12),
                ),
                const SizedBox(height: 12),
                Row(
                  children: [
                    _policyChoice('VENDOR_ONLY', 'Official Cards Only'),
                    const SizedBox(width: 8),
                    _policyChoice('ALLOW_ALL', 'Allow All Cards'),
                  ],
                ),
                const SizedBox(height: 12),
                _darkField(_prefixCtrl, 'Vendor Watermark Prefix (e.g. GTECH)'),
                const SizedBox(height: 12),
                SizedBox(
                  width: double.infinity,
                  height: 42,
                  child: ElevatedButton(
                    style: ElevatedButton.styleFrom(backgroundColor: const Color(0xFF0284C7)),
                    onPressed: _savingPolicy ? null : _savePolicy,
                    child: Text(_savingPolicy ? 'Saving...' : 'Save Machine Policy'),
                  ),
                ),
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),

        // Cloud Watermarker Card
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'Cloud Card Watermarker & Auto-Programmer',
                  style: TextStyle(color: Colors.white, fontSize: 15, fontWeight: FontWeight.w800),
                ),
                const SizedBox(height: 4),
                const Text(
                  'Tap blank cards on the machine reader to auto-watermark & enroll from the cloud (hold flat for 2s).',
                  style: TextStyle(color: Colors.white60, fontSize: 12),
                ),
                const SizedBox(height: 12),
                if (queueActive) ...[
                  Container(
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      color: const Color(0xFF10B981).withValues(alpha: 0.12),
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: const Color(0xFF10B981).withValues(alpha: 0.4)),
                    ),
                    child: Row(
                      children: [
                        const Icon(Icons.nfc, color: Color(0xFF10B981)),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Text(
                            'Watermark Queue Active: $completed / $total programmed',
                            style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w700),
                          ),
                        ),
                        TextButton(
                          onPressed: _cancelWatermarkQueue,
                          child: const Text('Cancel', style: TextStyle(color: Colors.redAccent)),
                        ),
                      ],
                    ),
                  ),
                ] else ...[
                  Wrap(
                    spacing: 8,
                    children: [1, 10, 50, 100].map((cnt) {
                      final selected = _watermarkCount == cnt;
                      return ChoiceChip(
                        label: Text('$cnt ${cnt == 1 ? 'Card' : 'Cards'}'),
                        selected: selected,
                        selectedColor: const Color(0xFF0284C7),
                        backgroundColor: const Color(0xFF0B0F19),
                        labelStyle: TextStyle(color: selected ? Colors.white : Colors.white70),
                        onSelected: (_) => setState(() => _watermarkCount = cnt),
                      );
                    }).toList(),
                  ),
                  const SizedBox(height: 10),
                  Row(
                    children: [
                      Expanded(child: _darkField(_clientCodeCtrl, 'Client Code (e.g. USR)')),
                      const SizedBox(width: 10),
                      SizedBox(
                        width: 110,
                        child: _darkField(_dailyLimitCtrl, 'Daily Limit', keyboardType: TextInputType.number),
                      ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  SizedBox(
                    width: double.infinity,
                    height: 44,
                    child: ElevatedButton.icon(
                      style: ElevatedButton.styleFrom(backgroundColor: const Color(0xFF10B981)),
                      onPressed: _startingQueue ? null : _startWatermarkQueue,
                      icon: const Icon(Icons.nfc),
                      label: Text(_startingQueue ? 'Starting...' : 'Start Cloud Watermark Queue'),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
      ],
    );
  }

  Widget _policyChoice(String value, String label) {
    final active = _cardPolicy == value;
    return Expanded(
      child: GestureDetector(
        onTap: () => setState(() => _cardPolicy = value),
        child: Container(
          padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 8),
          decoration: BoxDecoration(
            color: active ? const Color(0xFF0284C7).withValues(alpha: 0.2) : const Color(0xFF0B0F19),
            borderRadius: BorderRadius.circular(10),
            border: Border.all(
              color: active ? const Color(0xFF38BDF8) : Colors.white.withValues(alpha: 0.1),
            ),
          ),
          child: Text(
            label,
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w700,
              color: active ? const Color(0xFF38BDF8) : Colors.white60,
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildLogsTab() {
    if (_logs.isEmpty) {
      return Container(
        padding: const EdgeInsets.all(24),
        decoration: BoxDecoration(
          color: const Color(0xFF131B2E),
          borderRadius: BorderRadius.circular(12),
        ),
        child: const Text(
          'No RFID tap logs found.',
          textAlign: TextAlign.center,
          style: TextStyle(color: Colors.white54),
        ),
      );
    }

    return Column(
      children: _logs.map((l) {
        final isOk = l.status.contains('SUCCESS');
        return Card(
          margin: const EdgeInsets.only(bottom: 8),
          child: ListTile(
            dense: true,
            leading: Icon(
              isOk ? Icons.check_circle : Icons.block,
              color: isOk ? const Color(0xFF10B981) : Colors.redAccent,
            ),
            title: Text(
              '${l.username.isNotEmpty ? l.username : 'Unknown'} (${l.cardUid})',
              style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: 13),
            ),
            subtitle: Text(
              '${l.deviceCode} • ${l.timestamp}\n${l.status}',
              style: const TextStyle(color: Colors.white60, fontSize: 11),
            ),
          ),
        );
      }).toList(),
    );
  }
}
