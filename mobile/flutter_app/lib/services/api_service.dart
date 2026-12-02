import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import '../config/api_config.dart';
import '../models/models.dart';
import '../screens/login_screen.dart';

class ApiService {
  static final GlobalKey<NavigatorState> navigatorKey = GlobalKey<NavigatorState>();
  static final ApiService _instance = ApiService._internal();
  factory ApiService() => _instance;
  ApiService._internal();

  String _baseUrl = ApiConfig.defaultBaseUrl;
  String? _token;
  UserModel? _currentUser;

  String get baseUrl => _baseUrl;
  String? get token => _token;
  UserModel? get currentUser => _currentUser;
  bool get isAuthenticated => _token != null && _token!.isNotEmpty;

  void _handleAuthError() {
    _token = null;
    _currentUser = null;
    SharedPreferences.getInstance().then((prefs) {
      prefs.remove(ApiConfig.prefsTokenKey);
      prefs.remove(ApiConfig.prefsUserKey);
    });
    navigatorKey.currentState?.pushAndRemoveUntil(
      MaterialPageRoute(builder: (_) => const LoginScreen(sessionExpired: true)),
      (route) => false,
    );
  }

  Future<bool> validateSession() async {
    if (_token == null || _token!.isEmpty) return false;
    try {
      final uri = Uri.parse('$_baseUrl${ApiConfig.me}');
      final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 8));
      if (res.statusCode == 200) {
        final data = jsonDecode(res.body);
        _currentUser = UserModel.fromJson(data);
        return true;
      }
    } catch (_) {}
    _token = null;
    _currentUser = null;
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(ApiConfig.prefsTokenKey);
    await prefs.remove(ApiConfig.prefsUserKey);
    return false;
  }

  Future<void> init() async {
    final prefs = await SharedPreferences.getInstance();
    final savedServer = prefs.getString(ApiConfig.prefsServerKey);
    if (savedServer != null && savedServer.trim().isNotEmpty) {
      String clean = savedServer.trim().replaceAll(RegExp(r'/+$'), '');
      _baseUrl = clean.endsWith('/api/v1') ? clean : '$clean/api/v1';
    } else {
      _baseUrl = ApiConfig.defaultBaseUrl;
    }

    _token = prefs.getString(ApiConfig.prefsTokenKey);
    final userJsonStr = prefs.getString(ApiConfig.prefsUserKey);
    if (userJsonStr != null) {
      try {
        _currentUser = UserModel.fromJson(jsonDecode(userJsonStr));
      } catch (_) {}
    }
  }

  Future<void> setServerUrl(String newUrl) async {
    final prefs = await SharedPreferences.getInstance();
    String clean = newUrl.trim().replaceAll(RegExp(r'/+$'), '');
    _baseUrl = clean.endsWith('/api/v1') ? clean : '$clean/api/v1';
    await prefs.setString(ApiConfig.prefsServerKey, _baseUrl);
  }

  Map<String, String> _headers() {
    final map = <String, String>{
      'Content-Type': 'application/json',
      'Accept': 'application/json',
    };
    if (_token != null && _token!.isNotEmpty) {
      map['Authorization'] = 'Bearer $_token';
    }
    return map;
  }

  // Auth: Login
  Future<UserModel> login(String usernameOrEmail, String password) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.login}');
    final response = await http.post(
      uri,
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({
        'username_or_email': usernameOrEmail.trim(),
        'password': password.trim(),
      }),
    ).timeout(const Duration(seconds: 15));

    final data = jsonDecode(response.body);
    if (response.statusCode >= 200 && response.statusCode < 300) {
      _token = data['access_token'];
      _currentUser = UserModel.fromJson(data['user']);

      final prefs = await SharedPreferences.getInstance();
      if (_token != null) {
        await prefs.setString(ApiConfig.prefsTokenKey, _token!);
      }
      if (_currentUser != null) {
        await prefs.setString(ApiConfig.prefsUserKey, jsonEncode(_currentUser!.toJson()));
      }
      return _currentUser!;
    } else {
      final msg = data['detail'] ?? data['message'] ?? 'Login failed (${response.statusCode})';
      throw Exception(msg);
    }
  }

  Future<void> logout() async {
    _token = null;
    _currentUser = null;
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(ApiConfig.prefsTokenKey);
    await prefs.remove(ApiConfig.prefsUserKey);
  }

  // Get Fleet Devices (Robust parsing for both {devices: [...]} and {items: [...]})
  Future<List<DeviceModel>> getDevices({String? clientId}) async {
    String endpoint = '${ApiConfig.devices}?limit=150';
    if (clientId != null && clientId.isNotEmpty) {
      endpoint += '&client_id=$clientId';
    }
    final uri = Uri.parse('$_baseUrl$endpoint');
    final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 12));

    if (res.statusCode == 200) {
      final data = jsonDecode(res.body);
      List rawList = [];
      if (data is List) {
        rawList = data;
      } else if (data is Map) {
        rawList = data['devices'] ?? data['items'] ?? [];
      }
      return rawList.map((i) => DeviceModel.fromJson(i)).toList();
    } else if (res.statusCode == 401) {
      _handleAuthError();
      throw Exception('Session expired (401). Please log in again.');
    } else {
      throw Exception('Failed to load fleet devices (${res.statusCode})');
    }
  }

  // Get Real Fleet Stats from SuperAdmin endpoint (/manufacturer/platform-stats)
  Future<Map<String, dynamic>> getStats() async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.platformStats}');
    try {
      final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 10));
      if (res.statusCode == 200) {
        final d = jsonDecode(res.body);
        final modBreakdown = d['module_breakdown'] is Map ? d['module_breakdown'] : {};
        int activeMods = 0;
        modBreakdown.forEach((k, v) {
          if (v is num) activeMods += v.toInt();
        });

        return {
          'total_devices': d['devices_count'] ?? 0,
          'online_devices': d['online_devices_count'] ?? 0,
          'offline_devices': d['offline_devices_count'] ?? 0,
          'clients_count': d['clients_count'] ?? 0,
          'active_modules': activeMods > 0 ? activeMods : 4,
        };
      }
    } catch (_) {}
    return {
      'total_devices': 0,
      'online_devices': 0,
      'offline_devices': 0,
      'clients_count': 0,
      'active_modules': 4,
    };
  }

  // Get Hardware Discovery Queue (/devices/discovery-queue)
  Future<List<DiscoveryDeviceModel>> getDiscoveryQueue() async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.discoveryQueue}');
    try {
      final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 8));
      if (res.statusCode == 200) {
        final data = jsonDecode(res.body);
        List rawList = [];
        if (data is List) {
          rawList = data;
        } else if (data is Map) {
          rawList = data['items'] ?? data['queue'] ?? [];
        }
        return rawList.map((i) => DiscoveryDeviceModel.fromJson(i)).toList();
      }
    } catch (_) {}
    return [];
  }

  // Claim & Assign ID to Discovered Hardware
  Future<bool> claimDiscoveryDevice({
    required String macAddress,
    required String targetDeviceId,
    String? clientId,
  }) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.discoveryClaim}');
    final res = await http.post(
      uri,
      headers: _headers(),
      body: jsonEncode({
        'mac_address': macAddress,
        'device_id': targetDeviceId,
        'client_id': clientId,
        'device_type_code': 'VENDING_MACHINE',
      }),
    ).timeout(const Duration(seconds: 12));
    return res.statusCode >= 200 && res.statusCode < 300;
  }

  // Get Clients (Vendors)
  Future<List<ClientModel>> getClients() async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.clients}?limit=50');
    try {
      final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 10));
      if (res.statusCode == 200) {
        final data = jsonDecode(res.body);
        List list = (data is List) ? data : (data['clients'] ?? data['items'] ?? []);
        return list.map((i) => ClientModel.fromJson(i)).toList();
      }
    } catch (_) {}
    return [];
  }

  // Dynamic QR & Price Configuration (/orders/qr-config/{deviceId})
  Future<QrConfigModel> getQrConfig(String deviceId) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.qrConfig(deviceId)}');
    final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 10));
    if (res.statusCode == 200) {
      final data = jsonDecode(res.body);
      return QrConfigModel.fromJson(deviceId, data);
    } else {
      throw Exception('Failed to load QR configuration (${res.statusCode})');
    }
  }

  // Decode uploaded QR code image to UPI URI (/vending/decode-qr)
  Future<Map<String, dynamic>> decodeQrImage(String base64Image) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.decodeQr}');
    final res = await http.post(
      uri,
      headers: _headers(),
      body: jsonEncode({'image_data': base64Image}),
    ).timeout(const Duration(seconds: 15));
    if (res.statusCode >= 200 && res.statusCode < 300) {
      return jsonDecode(res.body) as Map<String, dynamic>;
    } else {
      throw Exception('QR decode failed (${res.statusCode}): ${res.body}');
    }
  }

  // Create Client Tenant / Vendor (/clients)
  Future<bool> createClient({
    required String clientCode,
    required String name,
    required String contactEmail,
    String? contactPhone,
    String? address,
    String? adminUsername,
    String? adminPassword,
    String? assignDeviceId,
  }) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.createClient}');
    final res = await http.post(
      uri,
      headers: _headers(),
      body: jsonEncode({
        'client_code': clientCode,
        'name': name,
        'contact_email': contactEmail,
        if (contactPhone != null && contactPhone.isNotEmpty) 'contact_phone': contactPhone,
        if (address != null && address.isNotEmpty) 'address': address,
        if (adminUsername != null && adminUsername.isNotEmpty) 'admin_username': adminUsername,
        if (adminPassword != null && adminPassword.isNotEmpty) 'admin_password': adminPassword,
        if (assignDeviceId != null && assignDeviceId.isNotEmpty) 'assign_device_id': assignDeviceId,
      }),
    ).timeout(const Duration(seconds: 15));
    if (res.statusCode >= 200 && res.statusCode < 300) {
      return true;
    } else {
      throw Exception('Create Vendor failed (${res.statusCode}): ${res.body}');
    }
  }

  // Create or Reset Vendor User Password (/clients/{clientId}/users)
  Future<bool> createClientUser({
    required String clientId,
    required String username,
    required String password,
    String? email,
    String? fullName,
  }) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.clientUsers(clientId)}');
    final res = await http.post(
      uri,
      headers: _headers(),
      body: jsonEncode({
        'username': username,
        'password': password,
        if (email != null && email.isNotEmpty) 'email': email,
        if (fullName != null && fullName.isNotEmpty) 'full_name': fullName,
      }),
    ).timeout(const Duration(seconds: 12));
    if (res.statusCode >= 200 && res.statusCode < 300) {
      return true;
    } else {
      throw Exception('Set Vendor User failed (${res.statusCode}): ${res.body}');
    }
  }

  // Register / Provision Physical Device (/devices)
  Future<bool> registerDevice({
    required String deviceTypeCode,
    required String hardwareId,
    String? macAddress,
    String? clientId,
  }) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.registerDevice}');
    final randomSuffix = DateTime.now().millisecondsSinceEpoch.toString().substring(7);
    final res = await http.post(
      uri,
      headers: _headers(),
      body: jsonEncode({
        'device_type_code': deviceTypeCode,
        'hardware_id': hardwareId,
        'chip_id': 'CHIP-$randomSuffix',
        'mac_address': (macAddress != null && macAddress.trim().isNotEmpty) ? macAddress.trim().toUpperCase() : 'AUTO:$randomSuffix',
        'factory_serial': 'SN-$randomSuffix',
        if (clientId != null && clientId.isNotEmpty) 'client_id': clientId,
      }),
    ).timeout(const Duration(seconds: 12));
    if (res.statusCode >= 200 && res.statusCode < 300) {
      return true;
    } else {
      throw Exception('Register Hardware failed (${res.statusCode}): ${res.body}');
    }
  }

  // Assign Machine to Vendor Client (/devices/{deviceId}/assign)
  Future<bool> assignDeviceToClient({
    required String deviceId,
    String? clientId,
  }) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.assignDevice(deviceId)}');
    final res = await http.post(
      uri,
      headers: _headers(),
      body: jsonEncode({
        'client_id': clientId,
      }),
    ).timeout(const Duration(seconds: 12));
    if (res.statusCode >= 200 && res.statusCode < 300) {
      return true;
    } else {
      throw Exception('Assign Device failed (${res.statusCode}): ${res.body}');
    }
  }

  // Upload Firmware Artifact (.bin) (/ota/firmware/upload)
  Future<bool> uploadFirmware({
    required List<int> fileBytes,
    required String filename,
    required String versionString,
    String deviceTypeCode = 'VENDING_MACHINE',
    String? targetDeviceId,
  }) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.firmwareUpload}');
    final req = http.MultipartRequest('POST', uri);
    final headers = _headers();
    headers.remove('Content-Type');
    req.headers.addAll(headers);
    req.fields['version_string'] = versionString;
    req.fields['device_type_code'] = deviceTypeCode;
    if (targetDeviceId != null && targetDeviceId.isNotEmpty) {
      req.fields['target_device_id'] = targetDeviceId;
    }
    req.files.add(http.MultipartFile.fromBytes('file', fileBytes, filename: filename));

    final streamedRes = await req.send().timeout(const Duration(seconds: 45));
    final res = await http.Response.fromStream(streamedRes);
    if (res.statusCode >= 200 && res.statusCode < 300) {
      return true;
    } else {
      throw Exception('Firmware Upload failed (${res.statusCode}): ${res.body}');
    }
  }

  Future<bool> updateQrConfig(String deviceId, {
    required double price,
    required String standeeUpiLink,
    String? productName,
    double? coinPrice,
    bool? stockManagementEnabled,
    int? currentStock,
    String? paymentMode,
    String? wifiSsid,
    String? wifiPassword,
  }) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.qrConfig(deviceId)}');
    final res = await http.put(
      uri,
      headers: _headers(),
      body: jsonEncode({
        'amount_rupees': price,
        'custom_qr_payload': standeeUpiLink,
        'standee_upi_link': standeeUpiLink,
        'product_name': productName ?? 'Commercial Vending Item',
        if (coinPrice != null) 'coin_price': coinPrice,
        if (stockManagementEnabled != null) 'stock_management_enabled': stockManagementEnabled,
        if (currentStock != null) 'current_stock': currentStock,
        if (paymentMode != null) 'payment_mode': paymentMode,
        if (wifiSsid != null) 'wifi_ssid': wifiSsid,
        if (wifiPassword != null) 'wifi_password': wifiPassword,
      }),
    ).timeout(const Duration(seconds: 12));
    return res.statusCode >= 200 && res.statusCode < 300;
  }

  // OTA Firmware Hub (/ota/firmware)
  Future<List<FirmwareModel>> getFirmwareList() async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.firmwareList}');
    try {
      final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 10));
      if (res.statusCode == 200) {
        final data = jsonDecode(res.body);
        List list = (data is List) ? data : (data['firmware_versions'] ?? data['firmware'] ?? data['items'] ?? []);
        return list.map((i) => FirmwareModel.fromJson(i)).toList();
      }
    } catch (_) {}
    return [];
  }

  // OTA Deployments Status (/ota/deployments)
  Future<List<OtaDeploymentModel>> getOtaDeployments() async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.otaDeployments}');
    try {
      final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 10));
      if (res.statusCode == 200) {
        final data = jsonDecode(res.body);
        List list = (data is List) ? data : (data['deployments'] ?? data['items'] ?? []);
        return list.map((i) => OtaDeploymentModel.fromJson(i)).toList();
      }
    } catch (_) {}
    return [];
  }

  // Push OTA Update to Machine (/ota/deploy)
  Future<bool> deployOtaUpdate(String deviceId, String firmwareVersionId) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.otaDeploy}');
    final res = await http.post(
      uri,
      headers: _headers(),
      body: jsonEncode({
        'device_ids': [deviceId],
        'firmware_version_id': firmwareVersionId,
        'rollout_strategy': 'IMMEDIATE',
      }),
    ).timeout(const Duration(seconds: 15));
    return res.statusCode >= 200 && res.statusCode < 300;
  }

  // Trigger Hardware Test Dispense
  Future<Map<String, dynamic>> triggerDispense(String deviceId, {int pulses = 1}) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.deviceDispense(deviceId)}');
    final res = await http.post(
      uri,
      headers: _headers(),
      body: jsonEncode({'pulses': pulses}),
    ).timeout(const Duration(seconds: 15));

    final data = jsonDecode(res.body);
    if (res.statusCode >= 200 && res.statusCode < 300) {
      return data;
    } else {
      throw Exception(data['detail'] ?? 'Dispense command failed');
    }
  }

  // Update Stock & Pricing
  Future<bool> updateDeviceConfig(String deviceId, {
    int? currentStock,
    int? maxStock,
    double? upiPrice,
    double? coinPrice,
    String? paymentMode,
  }) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.deviceConfig(deviceId)}');
    final body = <String, dynamic>{};
    if (currentStock != null) body['current_stock'] = currentStock;
    if (maxStock != null) body['max_stock'] = maxStock;
    if (upiPrice != null) body['upi_price'] = upiPrice;
    if (coinPrice != null) body['coin_price'] = coinPrice;
    if (paymentMode != null) body['payment_mode'] = paymentMode;

    final res = await http.put(uri, headers: _headers(), body: jsonEncode(body))
        .timeout(const Duration(seconds: 10));
    return res.statusCode >= 200 && res.statusCode < 300;
  }

  // ===========================================================================
  // RFID VENDING: Cards, Machine Policy, Cloud Watermarker & Tap Reports
  // ===========================================================================

  Future<List<RfidCardModel>> getRfidCards({String? deviceId, String? search}) async {
    final params = <String, String>{};
    if (deviceId != null && deviceId.isNotEmpty) params['device_id'] = deviceId;
    if (search != null && search.trim().isNotEmpty) params['search'] = search.trim();
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidCards}').replace(queryParameters: params.isEmpty ? null : params);
    try {
      final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 12));
      if (res.statusCode == 200) {
        final data = jsonDecode(res.body);
        final list = (data['cards'] is List) ? data['cards'] as List : [];
        return list.map((e) => RfidCardModel.fromJson(e)).toList();
      }
    } catch (_) {}
    return [];
  }

  Future<void> createRfidCard({
    required String cardUid,
    required String username,
    String? department,
    int dailyLimit = 1,
    String? deviceId,
    String? clientId,
  }) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidCards}');
    final body = <String, dynamic>{
      'card_uid': cardUid.trim().toUpperCase(),
      'username': username.trim(),
      'daily_limit': dailyLimit,
      'is_active': true,
    };
    if (department != null && department.trim().isNotEmpty) body['department'] = department.trim();
    if (deviceId != null && deviceId.isNotEmpty) body['device_id'] = deviceId;
    if (clientId != null && clientId.isNotEmpty) body['client_id'] = clientId;

    final res = await http.post(uri, headers: _headers(), body: jsonEncode(body))
        .timeout(const Duration(seconds: 12));
    if (res.statusCode < 200 || res.statusCode >= 300) {
      final data = jsonDecode(res.body);
      throw Exception(data['detail'] ?? 'Failed to add RFID card');
    }
  }

  Future<bool> updateRfidCard(String cardId, {bool? isActive, int? dailyLimit, String? username, String? department}) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidCard(cardId)}');
    final body = <String, dynamic>{};
    if (isActive != null) body['is_active'] = isActive;
    if (dailyLimit != null) body['daily_limit'] = dailyLimit;
    if (username != null) body['username'] = username;
    if (department != null) body['department'] = department;

    final res = await http.put(uri, headers: _headers(), body: jsonEncode(body))
        .timeout(const Duration(seconds: 10));
    return res.statusCode >= 200 && res.statusCode < 300;
  }

  Future<bool> deleteRfidCard(String cardId) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidCard(cardId)}');
    final res = await http.delete(uri, headers: _headers()).timeout(const Duration(seconds: 10));
    return res.statusCode >= 200 && res.statusCode < 300;
  }

  Future<Map<String, dynamic>> getRfidPolicy(String deviceId) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidPolicy(deviceId)}');
    try {
      final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 10));
      if (res.statusCode == 200) {
        return jsonDecode(res.body) as Map<String, dynamic>;
      }
    } catch (_) {}
    return {'card_policy': 'VENDOR_ONLY', 'vendor_prefix': 'GTECH'};
  }

  Future<bool> updateRfidPolicy(String deviceId, String cardPolicy, {String vendorPrefix = 'GTECH'}) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidPolicy(deviceId)}');
    final res = await http.post(
      uri,
      headers: _headers(),
      body: jsonEncode({
        'card_policy': cardPolicy,
        'vendor_prefix': vendorPrefix.trim().toUpperCase(),
      }),
    ).timeout(const Duration(seconds: 12));
    return res.statusCode >= 200 && res.statusCode < 300;
  }

  Future<Map<String, dynamic>> getRfidEnrollQueue(String deviceId) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidEnrollQueue(deviceId)}');
    try {
      final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 10));
      if (res.statusCode == 200) {
        return jsonDecode(res.body) as Map<String, dynamic>;
      }
    } catch (_) {}
    return {'active': false, 'total': 0, 'completed': 0, 'remaining': 0};
  }

  Future<Map<String, dynamic>> startRfidEnrollQueue(
    String deviceId, {
    required int count,
    String vendorPrefix = 'GTECH',
    String clientCode = 'USR',
    int dailyLimit = 1,
    bool writeToRfidBlock = true,
  }) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidEnrollQueue(deviceId)}');
    final res = await http.post(
      uri,
      headers: _headers(),
      body: jsonEncode({
        'device_id': deviceId,
        'count': count,
        'vendor_prefix': vendorPrefix.trim().toUpperCase(),
        'client_code': clientCode.trim().toUpperCase(),
        'start_number': 1,
        'pad_digits': 4,
        'daily_limit': dailyLimit,
        'write_to_rfid_block': writeToRfidBlock,
      }),
    ).timeout(const Duration(seconds: 15));
    final data = jsonDecode(res.body);
    if (res.statusCode >= 200 && res.statusCode < 300) {
      return data as Map<String, dynamic>;
    }
    throw Exception(data['detail'] ?? 'Failed to start cloud watermark queue');
  }

  Future<bool> cancelRfidEnrollQueue(String deviceId) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidEnrollQueueCancel(deviceId)}');
    final res = await http.post(uri, headers: _headers()).timeout(const Duration(seconds: 10));
    return res.statusCode >= 200 && res.statusCode < 300;
  }

  Future<List<RfidLogModel>> getRfidReports({String? deviceId, String? search}) async {
    final params = <String, String>{'limit': '100'};
    if (deviceId != null && deviceId.isNotEmpty) params['device_id'] = deviceId;
    if (search != null && search.trim().isNotEmpty) params['search'] = search.trim();
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidReports}').replace(queryParameters: params);
    try {
      final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 12));
      if (res.statusCode == 200) {
        final data = jsonDecode(res.body);
        final list = (data['logs'] is List) ? data['logs'] as List : [];
        return list.map((e) => RfidLogModel.fromJson(e)).toList();
      }
    } catch (_) {}
    return [];
  }

  // Method A: Bulk Upload CSV
  Future<Map<String, dynamic>> bulkUploadRfidCsv(String csvContent, {String? deviceId, String? clientId}) async {
    final params = <String, String>{};
    if (deviceId != null && deviceId.isNotEmpty) params['device_id'] = deviceId;
    if (clientId != null && clientId.isNotEmpty) params['client_id'] = clientId;
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidBulkUpload}').replace(queryParameters: params.isEmpty ? null : params);

    final request = http.MultipartRequest('POST', uri);
    if (_token != null && _token!.isNotEmpty) {
      request.headers['Authorization'] = 'Bearer $_token';
    }
    request.files.add(http.MultipartFile.fromString('file', csvContent, filename: 'rfid_cards.csv'));

    final streamed = await request.send().timeout(const Duration(seconds: 20));
    final body = await streamed.stream.bytesToString();
    final data = jsonDecode(body);
    if (streamed.statusCode >= 200 && streamed.statusCode < 300) {
      return data as Map<String, dynamic>;
    }
    throw Exception(data['detail'] ?? 'Bulk upload failed');
  }

  // Method B: Batch Range Generate
  Future<Map<String, dynamic>> batchGenerateRfidCards({
    String? deviceId,
    String? clientId,
    required String prefix,
    required String uidPrefix,
    required int startNum,
    required int endNum,
    int dailyLimit = 1,
    String department = 'Batch Generated',
  }) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidBatchGenerate}');
    final body = <String, dynamic>{
      'prefix': prefix.trim(),
      'uid_prefix': uidPrefix.trim().toUpperCase(),
      'start_num': startNum,
      'end_num': endNum,
      'pad_digits': 4,
      'department': department.trim(),
      'daily_limit': dailyLimit,
    };
    if (deviceId != null && deviceId.isNotEmpty) body['device_id'] = deviceId;
    if (clientId != null && clientId.isNotEmpty) body['client_id'] = clientId;

    final res = await http.post(uri, headers: _headers(), body: jsonEncode(body))
        .timeout(const Duration(seconds: 20));
    final data = jsonDecode(res.body);
    if (res.statusCode >= 200 && res.statusCode < 300) {
      return data as Map<String, dynamic>;
    }
    throw Exception(data['detail'] ?? 'Batch generate failed');
  }

  // Method C: Live Tap Enroll Mode
  Future<bool> toggleRfidEnrollMode(String deviceId, bool enabled) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidEnrollMode(deviceId)}');
    final res = await http.post(
      uri,
      headers: _headers(),
      body: jsonEncode({'enabled': enabled}),
    ).timeout(const Duration(seconds: 10));
    return res.statusCode >= 200 && res.statusCode < 300;
  }

  Future<Map<String, dynamic>> getRfidEnrollStatus(String deviceId) async {
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidEnrollStatus(deviceId)}');
    try {
      final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 8));
      if (res.statusCode == 200) {
        return jsonDecode(res.body) as Map<String, dynamic>;
      }
    } catch (_) {}
    return {'enroll_active': false, 'last_uid': null};
  }

  // Export Tap Logs CSV
  Future<String> exportRfidLogsCsv({String? deviceId}) async {
    final params = <String, String>{'format': 'csv'};
    if (deviceId != null && deviceId.isNotEmpty) params['device_id'] = deviceId;
    final uri = Uri.parse('$_baseUrl${ApiConfig.rfidReportsExport}').replace(queryParameters: params);
    final res = await http.get(uri, headers: _headers()).timeout(const Duration(seconds: 20));
    if (res.statusCode == 200) {
      return res.body;
    }
    throw Exception('Failed to export logs (${res.statusCode})');
  }
}
