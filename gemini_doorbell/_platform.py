"""Private macOS data access and binary decoding primitives."""
import ctypes


class LocalDataError(Exception):
    pass


def fields(data):
    if len(data) > 8 * 1024 * 1024:
        raise LocalDataError('Unsupported local data size')
    position = 0

    def integer():
        nonlocal position
        value = 0
        for index in range(10):
            if position >= len(data):
                raise LocalDataError('Incomplete local data')
            byte = data[position]
            position += 1
            value |= (byte & 127) << (index * 7)
            if byte < 128:
                return value
        raise LocalDataError('Unsupported local data encoding')

    while position < len(data):
        tag = integer()
        number, wire = tag >> 3, tag & 7
        if not 0 < number <= 536870911:
            raise LocalDataError('Unsupported local data encoding')
        if wire == 0:
            value = integer()
        elif wire in (1, 2, 5):
            size = integer() if wire == 2 else 8 if wire == 1 else 4
            if size > len(data) - position:
                raise LocalDataError('Incomplete local data')
            value = data[position:position + size]
            position += size
        else:
            raise LocalDataError('Unsupported local data encoding')
        yield number, wire, value


def read_data_keys():
    """Read the existing native client item; return only user-data keys."""
    cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    security = ctypes.CDLL('/System/Library/Frameworks/Security.framework/Security')
    pointer = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [pointer, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = pointer
    cf.CFDictionaryCreate.argtypes = [pointer, ctypes.POINTER(pointer), ctypes.POINTER(pointer),
                                      ctypes.c_long, pointer, pointer]
    cf.CFDictionaryCreate.restype = pointer
    cf.CFDataGetLength.argtypes = [pointer]
    cf.CFDataGetLength.restype = ctypes.c_long
    cf.CFDataGetBytePtr.argtypes = [pointer]
    cf.CFDataGetBytePtr.restype = pointer
    cf.CFRelease.argtypes = [pointer]
    security.SecItemCopyMatching.argtypes = [pointer, ctypes.POINTER(pointer)]
    security.SecItemCopyMatching.restype = ctypes.c_int32
    constant = lambda library, name: pointer.in_dll(library, name).value
    strings, query = [], None
    result = pointer()
    try:
        def string(value):
            item = cf.CFStringCreateWithCString(None, value.encode(), 0x08000100)
            if not item:
                raise LocalDataError('Local client data is unavailable')
            strings.append(item)
            return item

        pairs = [
            (constant(security, 'kSecClass'), constant(security, 'kSecClassGenericPassword')),
            (constant(security, 'kSecAttrService'), string('Gemini Safe Storage')),
            (constant(security, 'kSecAttrAccount'), string('Gemini Keys')),
            (constant(security, 'kSecReturnData'), constant(cf, 'kCFBooleanTrue')),
            (constant(security, 'kSecMatchLimit'), constant(security, 'kSecMatchLimitOne')),
            (constant(security, 'kSecUseAuthenticationUI'), constant(security, 'kSecUseAuthenticationUIFail')),
        ]
        key_array = (pointer * len(pairs))(*(key for key, value in pairs))
        value_array = (pointer * len(pairs))(*(value for key, value in pairs))
        query = cf.CFDictionaryCreate(None, key_array, value_array, len(pairs), None, None)
        if security.SecItemCopyMatching(query, ctypes.byref(result)):
            raise LocalDataError('Local Gemini data access is not authorized on this Mac')
        length = cf.CFDataGetLength(result)
        if not 0 < length < 1024 * 1024:
            raise LocalDataError('Unsupported local client data')
        store = ctypes.string_at(cf.CFDataGetBytePtr(result), length)
        keys = {}
        for number, wire, value in fields(store):
            if number == 2 and wire == 2:
                item = {number: value for number, wire, value in fields(value)}
                if item.get(1) == 2:
                    version, key = item.get(2), item.get(4)
                    if not isinstance(version, int) or not isinstance(key, bytes) or len(key) != 32:
                        raise LocalDataError('Unsupported local client data')
                    keys[version] = key
        if not keys:
            raise LocalDataError('Local Gemini data is unavailable')
        return keys
    finally:
        if result.value:
            cf.CFRelease(result)
        if query:
            cf.CFRelease(query)
        for item in strings:
            cf.CFRelease(item)
