import 'dart:async';
import 'dart:io';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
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
              'Enroll • Quota • Policy • Watermarker • Logs',
              style: TextStyle(fontSize: 11, color: Color(0xFF38BDF8)),
            ),
          ],
        ),
      ),
      body: SingleChildScrollView(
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
  int _subTab = 0; // 0: Cards, 1: Enroll & Watermark, 2: Policy, 3: Tap Logs
  String? _selectedDeviceId;
  bool _loading = false;
  bool _downloadingCsv = false;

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

  // Method C: Live Tap Enroll state
  bool _liveEnrollActive = false;
  String? _liveCapturedUid;
  Timer? _enrollPollTimer;

  List<DeviceModel> get _rfidDevices => widget.devices
      .where((d) => d.rfidEnabled || d.deviceId.toUpperCase().contains('RFID'))
      .toList();

  @override
  void initState() {
    super.initState();
    final rfidList = _rfidDevices;
    if (widget.initialDeviceId != null &&
        rfidList.any((d) => d.deviceId == widget.initialDeviceId)) {
      _selectedDeviceId = widget.initialDeviceId;
    } else if (rfidList.isNotEmpty) {
      _selectedDeviceId = rfidList.first.deviceId;
    }
    _loadAll();
  }

  @override
  void dispose() {
    _enrollPollTimer?.cancel();
    _searchCtrl.dispose();
    _prefixCtrl.dispose();
    _clientCodeCtrl.dispose();
    _dailyLimitCtrl.dispose();
    super.dispose();
  }

  DeviceModel? get _selectedDevice {
    final rfidList = _rfidDevices;
    if (_selectedDeviceId == null) return rfidList.isNotEmpty ? rfidList.first : null;
    try {
      return rfidList.firstWhere((d) => d.deviceId == _selectedDeviceId);
    } catch (_) {
      return rfidList.isNotEmpty ? rfidList.first : null;
    }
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

  Future<void> _toggleLiveTapEnroll(bool enable) async {
    if (_selectedDeviceId == null) return;
    final ok = await _api.toggleRfidEnrollMode(_selectedDeviceId!, enable);
    if (!mounted) return;
    if (ok) {
      setState(() {
        _liveEnrollActive = enable;
        if (!enable) _liveCapturedUid = null;
      });
      _enrollPollTimer?.cancel();
      if (enable) {
        _enrollPollTimer = Timer.periodic(const Duration(seconds: 2), (_) async {
          if (!mounted || !_liveEnrollActive || _selectedDeviceId == null) return;
          final st = await _api.getRfidEnrollStatus(_selectedDeviceId!);
          if (!mounted) return;
          final active = st['enroll_active'] == true;
          final uid = st['last_uid']?.toString();
          setState(() {
            _liveEnrollActive = active;
            if (uid != null && uid.isNotEmpty) _liveCapturedUid = uid;
          });
          if (!active) _enrollPollTimer?.cancel();
        });
      }
    }
  }

  Future<void> _downloadTapLogsCsv() async {
    setState(() => _downloadingCsv = true);
    try {
      final csv = await _api.exportRfidLogsCsv(deviceId: _selectedDeviceId);
      await Clipboard.setData(ClipboardData(text: csv));

      String savedPath = 'Clipboard';
      try {
        final fileName = 'rfid_logs_${_selectedDeviceId ?? 'all'}_${DateTime.now().millisecondsSinceEpoch}.csv';
        final downloadDir = Directory('/storage/emulated/0/Download');
        final targetDir = await downloadDir.exists() ? downloadDir : Directory.systemTemp;
        final file = File('${targetDir.path}/$fileName');
        await file.writeAsString(csv);
        savedPath = file.path;
      } catch (_) {}

      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('Logs exported! Saved to $savedPath & copied to clipboard.'),
          backgroundColor: const Color(0xFF10B981),
          duration: const Duration(seconds: 4),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Export failed: $e'), backgroundColor: Colors.red),
      );
    } finally {
      if (mounted) setState(() => _downloadingCsv = false);
    }
  }

  void _showAddCardDialog({String? prefillUid}) {
    final uidCtrl = TextEditingController(text: prefillUid ?? '');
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
                '➕ Add Single RFID Card',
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
                    width: 115,
                    child: _darkField(limitCtrl, 'Daily Quota', keyboardType: TextInputType.number),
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
                            final dev = _selectedDevice;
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

  void _showEditQuotaDialog(RfidCardModel card) {
    final nameCtrl = TextEditingController(text: card.username);
    final deptCtrl = TextEditingController(text: card.department ?? '');
    final limitCtrl = TextEditingController(text: '${card.dailyLimit}');
    bool saving = false;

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
              Text(
                'Edit Quota & Card (${card.cardUid})',
                style: const TextStyle(color: Colors.white, fontSize: 17, fontWeight: FontWeight.w800),
              ),
              const SizedBox(height: 14),
              _darkField(nameCtrl, 'Cardholder Name'),
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(child: _darkField(deptCtrl, 'Department')),
                  const SizedBox(width: 10),
                  SizedBox(
                    width: 115,
                    child: _darkField(limitCtrl, 'Daily Quota', keyboardType: TextInputType.number),
                  ),
                ],
              ),
              const SizedBox(height: 16),
              SizedBox(
                height: 46,
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFF10B981),
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                  ),
                  onPressed: saving
                      ? null
                      : () async {
                          setModalState(() => saving = true);
                          final ok = await _api.updateRfidCard(
                            card.id,
                            username: nameCtrl.text.trim(),
                            department: deptCtrl.text.trim(),
                            dailyLimit: int.tryParse(limitCtrl.text.trim()) ?? card.dailyLimit,
                          );
                          if (!ctx.mounted) return;
                          Navigator.pop(ctx);
                          if (ok) await _loadAll();
                        },
                  child: Text(saving ? 'Saving...' : 'Update Quota & Details'),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  void _showBulkUploadDialog() {
    final csvCtrl = TextEditingController(
      text: 'card_uid,username,department,daily_limit\nA1B2C3D4,John Doe,Operations,2\n',
    );
    bool uploading = false;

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
                '📁 Bulk Upload (Method A)',
                style: TextStyle(color: Colors.white, fontSize: 18, fontWeight: FontWeight.w800),
              ),
              const SizedBox(height: 6),
              const Text(
                'Paste CSV rows (header: card_uid,username,department,daily_limit)',
                style: TextStyle(color: Colors.white60, fontSize: 12),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: csvCtrl,
                maxLines: 6,
                style: const TextStyle(color: Colors.white, fontFamily: 'monospace', fontSize: 12),
                decoration: InputDecoration(
                  filled: true,
                  fillColor: const Color(0xFF0B0F19),
                  border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
                ),
              ),
              const SizedBox(height: 14),
              SizedBox(
                height: 46,
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(backgroundColor: const Color(0xFF0284C7)),
                  onPressed: uploading
                      ? null
                      : () async {
                          setModalState(() => uploading = true);
                          try {
                            final dev = _selectedDevice;
                            final res = await _api.bulkUploadRfidCsv(
                              csvCtrl.text,
                              deviceId: dev?.deviceId,
                              clientId: dev?.clientId,
                            );
                            if (!ctx.mounted) return;
                            Navigator.pop(ctx);
                            ScaffoldMessenger.of(context).showSnackBar(
                              SnackBar(
                                content: Text('Bulk upload complete: ${res['created'] ?? 0} added, ${res['updated'] ?? 0} updated.'),
                                backgroundColor: const Color(0xFF10B981),
                              ),
                            );
                            await _loadAll();
                          } catch (e) {
                            setModalState(() => uploading = false);
                            if (!ctx.mounted) return;
                            ScaffoldMessenger.of(ctx).showSnackBar(
                              SnackBar(content: Text('$e'), backgroundColor: Colors.red),
                            );
                          }
                        },
                  child: Text(uploading ? 'Uploading...' : 'Upload CSV Cards'),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  void _showBatchRangeDialog() {
    final prefixCtrl = TextEditingController(text: 'USER-');
    final uidPrefixCtrl = TextEditingController(text: 'RFID-');
    final startCtrl = TextEditingController(text: '1');
    final endCtrl = TextEditingController(text: '50');
    final limitCtrl = TextEditingController(text: '1');
    bool generating = false;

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
                '⚡ Batch Range (Method B)',
                style: TextStyle(color: Colors.white, fontSize: 18, fontWeight: FontWeight.w800),
              ),
              const SizedBox(height: 12),
              Row(
                children: [
                  Expanded(child: _darkField(prefixCtrl, 'Name Prefix (USER-)')),
                  const SizedBox(width: 10),
                  Expanded(child: _darkField(uidPrefixCtrl, 'UID Prefix (RFID-)')),
                ],
              ),
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(child: _darkField(startCtrl, 'Start #', keyboardType: TextInputType.number)),
                  const SizedBox(width: 8),
                  Expanded(child: _darkField(endCtrl, 'End #', keyboardType: TextInputType.number)),
                  const SizedBox(width: 8),
                  Expanded(child: _darkField(limitCtrl, 'Daily Quota', keyboardType: TextInputType.number)),
                ],
              ),
              const SizedBox(height: 16),
              SizedBox(
                height: 46,
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(backgroundColor: const Color(0xFF8B5CF6)),
                  onPressed: generating
                      ? null
                      : () async {
                          setModalState(() => generating = true);
                          try {
                            final dev = _selectedDevice;
                            final res = await _api.batchGenerateRfidCards(
                              deviceId: dev?.deviceId,
                              clientId: dev?.clientId,
                              prefix: prefixCtrl.text,
                              uidPrefix: uidPrefixCtrl.text,
                              startNum: int.tryParse(startCtrl.text.trim()) ?? 1,
                              endNum: int.tryParse(endCtrl.text.trim()) ?? 50,
                              dailyLimit: int.tryParse(limitCtrl.text.trim()) ?? 1,
                            );
                            if (!ctx.mounted) return;
                            Navigator.pop(ctx);
                            ScaffoldMessenger.of(context).showSnackBar(
                              SnackBar(
                                content: Text('Generated ${res['created'] ?? 0} batch cards!'),
                                backgroundColor: const Color(0xFF10B981),
                              ),
                            );
                            await _loadAll();
                          } catch (e) {
                            setModalState(() => generating = false);
                            if (!ctx.mounted) return;
                            ScaffoldMessenger.of(ctx).showSnackBar(
                              SnackBar(content: Text('$e'), backgroundColor: Colors.red),
                            );
                          }
                        },
                  child: Text(generating ? 'Generating...' : 'Generate Batch Cards'),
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
    final rfidList = _rfidDevices;

    if (rfidList.isEmpty) {
      return Container(
        padding: const EdgeInsets.all(24),
        decoration: BoxDecoration(
          color: const Color(0xFF131B2E),
          borderRadius: BorderRadius.circular(14),
        ),
        child: const Column(
          children: [
            Icon(Icons.nfc, color: Color(0xFF38BDF8), size: 42),
            SizedBox(height: 10),
            Text(
              'No RFID Terminals Found',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.w700),
            ),
            SizedBox(height: 4),
            Text(
              'Only RFID-enabled machines appear here (VM-series machines are excluded).',
              textAlign: TextAlign.center,
              style: TextStyle(color: Colors.white54, fontSize: 12),
            ),
          ],
        ),
      );
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // RFID Machine Selector (RFID machines only!) + Refresh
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
                    value: rfidList.any((d) => d.deviceId == _selectedDeviceId) ? _selectedDeviceId : null,
                    hint: const Text('Select RFID Terminal', style: TextStyle(color: Colors.white70)),
                    dropdownColor: const Color(0xFF131B2E),
                    isExpanded: true,
                    style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w600),
                    items: rfidList.map((d) {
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

        // 4 Sub-tab Pills
        Container(
          padding: const EdgeInsets.all(4),
          decoration: BoxDecoration(
            color: const Color(0xFF131B2E),
            borderRadius: BorderRadius.circular(10),
          ),
          child: Row(
            children: [
              _subTabBtn(0, 'Cards (${_cards.length})'),
              _subTabBtn(1, 'Enroll'),
              _subTabBtn(2, 'Policy'),
              _subTabBtn(3, 'Logs'),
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
          if (_subTab == 1) _buildEnrollAndWatermarkTab(),
          if (_subTab == 2) _buildPolicyTab(),
          if (_subTab == 3) _buildLogsTab(),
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
        // Quick Action Bar: + Add Single Card, Bulk Upload, Batch Range
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            ElevatedButton.icon(
              onPressed: () => _showAddCardDialog(),
              icon: const Icon(Icons.add, size: 17),
              label: const Text('+ Add Single Card'),
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF10B981),
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              ),
            ),
            ElevatedButton.icon(
              onPressed: _showBulkUploadDialog,
              icon: const Icon(Icons.upload_file, size: 17),
              label: const Text('📁 Bulk Upload (Method A)'),
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF0284C7),
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              ),
            ),
            ElevatedButton.icon(
              onPressed: _showBatchRangeDialog,
              icon: const Icon(Icons.bolt, size: 17),
              label: const Text('⚡ Batch Range (Method B)'),
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF8B5CF6),
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              ),
            ),
          ],
        ),
        const SizedBox(height: 10),

        TextField(
          controller: _searchCtrl,
          style: const TextStyle(color: Colors.white, fontSize: 13),
          onSubmitted: (_) => _loadAll(),
          decoration: InputDecoration(
            hintText: 'Search UID, username, or department...',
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
        const SizedBox(height: 12),

        if (_cards.isEmpty)
          Container(
            padding: const EdgeInsets.all(24),
            decoration: BoxDecoration(
              color: const Color(0xFF131B2E),
              borderRadius: BorderRadius.circular(12),
            ),
            child: const Text(
              'No RFID cards found for this terminal.',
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
                              'UID: ${c.cardUid} • Quota: ${c.usedToday}/${c.dailyLimit}/day',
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
                      IconButton(
                        tooltip: 'Edit Quota',
                        icon: const Icon(Icons.tune, color: Color(0xFFF59E0B), size: 20),
                        onPressed: () => _showEditQuotaDialog(c),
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

  Widget _buildEnrollAndWatermarkTab() {
    final queueActive = _queueStatus['active'] == true;
    final completed = _queueStatus['completed'] ?? 0;
    final total = _queueStatus['total'] ?? 0;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        // Method C: Live Tap Enroll
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    const Expanded(
                      child: Text(
                        '📡 Live Tap Enroll (Method C)',
                        style: TextStyle(color: Colors.white, fontSize: 15, fontWeight: FontWeight.w800),
                      ),
                    ),
                    Switch(
                      value: _liveEnrollActive,
                      activeThumbColor: const Color(0xFF10B981),
                      onChanged: _toggleLiveTapEnroll,
                    ),
                  ],
                ),
                const Text(
                  'Turn ON, then tap any physical RFID card on the machine reader to capture its UID live.',
                  style: TextStyle(color: Colors.white60, fontSize: 12),
                ),
                if (_liveEnrollActive) ...[
                  const SizedBox(height: 10),
                  Container(
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: const Color(0xFF0284C7).withValues(alpha: 0.14),
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: Row(
                      children: [
                        const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2, color: Color(0xFF38BDF8)),
                        ),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Text(
                            _liveCapturedUid != null
                                ? 'Captured UID: $_liveCapturedUid'
                                : 'Listening for card tap on $_selectedDeviceId...',
                            style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: 13),
                          ),
                        ),
                        if (_liveCapturedUid != null)
                          ElevatedButton(
                            onPressed: () => _showAddCardDialog(prefillUid: _liveCapturedUid),
                            style: ElevatedButton.styleFrom(backgroundColor: const Color(0xFF10B981)),
                            child: const Text('Save'),
                          ),
                      ],
                    ),
                  ),
                ],
              ],
            ),
          ),
        ),
        const SizedBox(height: 12),

        // Method D: Cloud Card Watermarker & Auto-Programmer
        Card(
          child: Padding(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  '✍️ Cloud Card Watermarker & Auto-Programmer',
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
                        width: 115,
                        child: _darkField(_dailyLimitCtrl, 'Daily Quota', keyboardType: TextInputType.number),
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

  Widget _buildPolicyTab() {
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              '🛡️ Machine Card Policy',
              style: TextStyle(color: Colors.white, fontSize: 16, fontWeight: FontWeight.w800),
            ),
            const SizedBox(height: 4),
            const Text(
              'Control whether only official watermarked G-TECH cards or any outside RFID card can vend.',
              style: TextStyle(color: Colors.white60, fontSize: 12),
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                _policyChoice('VENDOR_ONLY', 'Official G-TECH Only'),
                const SizedBox(width: 8),
                _policyChoice('ALLOW_ALL', 'Allow All Cards'),
              ],
            ),
            const SizedBox(height: 12),
            _darkField(_prefixCtrl, 'Vendor Watermark Prefix (e.g. GTECH)'),
            const SizedBox(height: 12),
            SizedBox(
              width: double.infinity,
              height: 44,
              child: ElevatedButton(
                style: ElevatedButton.styleFrom(backgroundColor: const Color(0xFF0284C7)),
                onPressed: _savingPolicy ? null : _savePolicy,
                child: Text(_savingPolicy ? 'Saving...' : 'Save Machine Card Policy'),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _policyChoice(String value, String label) {
    final active = _cardPolicy == value;
    return Expanded(
      child: GestureDetector(
        onTap: () => setState(() => _cardPolicy = value),
        child: Container(
          padding: const EdgeInsets.symmetric(vertical: 12, horizontal: 8),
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
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ElevatedButton.icon(
          onPressed: _downloadingCsv ? null : _downloadTapLogsCsv,
          icon: const Icon(Icons.download),
          label: Text(_downloadingCsv ? 'Exporting CSV...' : '📥 Download Tap Logs (CSV)'),
          style: ElevatedButton.styleFrom(
            backgroundColor: const Color(0xFF0284C7),
            padding: const EdgeInsets.symmetric(vertical: 12),
          ),
        ),
        const SizedBox(height: 12),
        if (_logs.isEmpty)
          Container(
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
          )
        else
          ..._logs.map((l) {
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
          }),
      ],
    );
  }
}
