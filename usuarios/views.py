import json, re, requests, unicodedata, logging, secrets, traceback, uuid

from datetime import datetime, timedelta, time
from decimal import Decimal, InvalidOperation

# 2. Django Core
from django.db import models, transaction
from django.db.models import Count, Sum, F, Q
from django.shortcuts import render, redirect, get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.http import FileResponse, JsonResponse, HttpResponse
from django.views import View
from django.contrib.auth import authenticate, login
from django.contrib.auth.hashers import make_password, check_password
from django.contrib.auth.signals import user_logged_in
from django.contrib.auth.decorators import login_required
from django.utils.html import strip_tags
from django.utils.timezone import now
from django.utils.decorators import method_decorator
from django.utils import timezone
from django.core.paginator import Paginator
from django.core.mail import send_mail
from django.core.cache import cache
from django.conf import settings
from django.db import IntegrityError

# 3. Third Party (Rest Framework / ZoneInfo)
try:
    from zoneinfo import ZoneInfo
    ARG_TZ = ZoneInfo('America/Argentina/Buenos_Aires')
except ImportError:
    import pytz
    ARG_TZ = pytz.timezone('America/Argentina/Buenos_Aires')

from rest_framework import viewsets, status, generics, filters, serializers
from rest_framework.pagination import PageNumberPagination
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes, authentication_classes, action
from rest_framework.permissions import IsAuthenticated, AllowAny, IsAuthenticatedOrReadOnly, IsAdminUser
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response 

# 4. Local App Imports
from .models import (
    Rol, Permiso, Usuario, Servicio, CategoriaProducto, CategoriaServicio, 
    Producto, Turno, Proveedor, Venta, DetalleVenta, MetodoPago, Pedido, 
    DetallePedido, ListaPrecioProveedor, HistorialPrecios, Marca, 
    InteresTurnoLiberado, Cotizacion, SolicitudPresupuesto, 
    PromocionReactivacion, Auditoria, PasswordResetToken, PedidoWeb, 
    ConfiguracionSistema, Silla, NotaCredito, Caja, SesionCaja, MovimientoCaja, HistorialStock, HorarioAtencion
)
from .serializers import (
    LoginSerializer, ProveedorSerializer, ProductoSerializer, VentaSerializer, 
    DetalleVentaSerializer, CategoriaProductoSerializer, MetodoPagoSerializer, 
    VentaUpdateSerializer, CategoriaServicioSerializer, PedidoSerializer, 
    DetallePedidoSerializer, PedidoRecepcionSerializer, PedidoBusquedaSerializer, 
    ListaPrecioProveedorSerializer, HistorialPreciosSerializer, PrecioSugeridoSerializer, 
    ActualizarListaPreciosSerializer, CotizacionExternaSerializer, SolicitudPresupuestoSerializer, 
    MarcaSerializer, AuditoriaSerializer, SolicitarResetPasswordSerializer, 
    ResetPasswordConfirmarSerializer, ServicioSerializer, RolSerializer, 
    PermisoSerializer, TurnoSerializer, ConfiguracionSistemaSerializer, NotaCreditoSerializer, 
    CajaSerializer, SesionCajaSerializer, MovimientoCajaSerializer
)
from .forms import UsuarioForm 
from .mercadopago_service import MercadoPagoService
from .pdf_utils import (
    generar_comprobante_venta, generar_reporte_ventas, generar_comprobante_turno,
    generar_comprobante_pedido_web, generar_cierre_caja_pdf,
    generar_balance_operativo_pdf, generar_reporte_estrategico_pdf, generar_pdf_error,
)
from .pdf_institucional import (
    obtener_datos_emision, puede_descargar_comprobante, es_admin_o_recepcion,
)
from .turno_service import TurnoService

# Configuración del logger
logger = logging.getLogger(__name__)


def get_horarios_cache():
    data = cache.get('horarios_atencion_values')
    if data is None:
        data = list(HorarioAtencion.objects.all().order_by('dia_semana').values())
        cache.set('horarios_atencion_values', data, 300)

    # Normalizar horarios a datetime.time: la caché puede contener strings
    # ("HH:MM:SS" o "HH:MM") si otro endpoint la pobló con serializer data.
    def _a_time(valor):
        if isinstance(valor, str):
            fmt = "%H:%M:%S" if len(valor) > 5 else "%H:%M"
            return datetime.strptime(valor, fmt).time()
        return valor

    for h in data:
        for campo in ('hora_apertura_manana', 'hora_cierre_manana', 'hora_apertura_tarde', 'hora_cierre_tarde'):
            h[campo] = _a_time(h[campo])
    return data


# ================================
# Funciones Auxiliares
# ================================

def get_rol_abreviado(rol_largo):
    """Mapea los roles largos del modelo a los códigos cortos esperados por el frontend."""
    if not rol_largo:
        return 'CLI'
    rol = rol_largo.upper()
    if rol == 'ADMINISTRADOR':
        return 'ADMIN'
    elif rol == 'RECEPCIONISTA':
        return 'REC'
    elif rol == 'PELUQUERO':
        return 'PEL'
    elif rol == 'CLIENTE':
        return 'CLI'
    return 'CLI'


# ================================
# Usuarios
# ================================
@csrf_exempt
def listado_usuarios(request):
    if request.method != 'GET':
        return JsonResponse({'error': 'Método no permitido'}, status=405)

    q = request.GET.get('q', '').strip()
    rol_id = request.GET.get('rol_id')  # 🔹 nuevo parámetro para filtrar por rol
    usuarios = Usuario.objects.select_related('rol').all()
    
    if q:
        usuarios = usuarios.filter(
            Q(nombre__icontains=q) |
            Q(apellido__icontains=q) |
            Q(dni__icontains=q)
        )
    if rol_id:
        usuarios = usuarios.filter(rol_id=rol_id)

    data = [
        {
            'id': u.id,
            'nombre': u.nombre or '',
            'apellido': u.apellido or '',
            'dni': u.dni or '',
            'telefono': u.telefono or '',
            'rol_id': u.rol.id if u.rol else None,
            'rol_nombre': u.rol.nombre if u.rol else None,
            'correo': u.correo or '',
            'estado': (u.estado or 'ACTIVO').upper(),
            'fecha_creacion': u.fecha_creacion.isoformat() if u.fecha_creacion else ''
        } for u in usuarios
    ]
    return JsonResponse(data, safe=False)

@csrf_exempt
def crear_usuario(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)

    try:
        data = json.loads(request.body)
        print("📦 DATOS RECIBIDOS:", data)
    except json.JSONDecodeError:
        return JsonResponse({'status': 'error', 'message': 'JSON inválido'}, status=400)

    # =========================
    # 🔹 CAMPOS OBLIGATORIOS
    # =========================
    required_fields = ['nombre', 'apellido', 'dni', 'correo', 'contrasena']
    for field in required_fields:
        if not data.get(field):
            return JsonResponse({
                'status': 'error',
                'message': f'El campo {field} es obligatorio'
            }, status=400)

    # =========================
    # 🔹 VALIDACIONES
    # =========================

    # Nombre y apellido → solo letras
    if not re.match(r'^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ ]{2,50}$', data['nombre']):
        return JsonResponse({'status': 'error', 'message': 'El nombre solo debe contener letras y espacios (2-50 caracteres)'}, status=400)

    if not re.match(r'^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ ]{2,50}$', data['apellido']):
        return JsonResponse({'status': 'error', 'message': 'El apellido solo debe contener letras y espacios (2-50 caracteres)'}, status=400)

    # DNI → solo dígitos, 7 a 9 números
    if not re.match(r'^\d{7,9}$', data['dni']):
        return JsonResponse({'status': 'error', 'message': 'El DNI debe contener solo números (7-9 dígitos)'}, status=400)

    # Teléfono → opcional, pero formato válido
    telefono = data.get('telefono', '')
    if telefono and not re.match(r'^\+?\d{6,15}$', telefono):
        return JsonResponse({'status': 'error', 'message': 'El teléfono solo puede contener números y opcional "+" (6-15 dígitos)'}, status=400)

    # Correo → validación real
    if not re.match(r'^[\w\.-]+@[\w\.-]+\.\w+$', data['correo']):
        return JsonResponse({'status': 'error', 'message': 'Correo electrónico inválido'}, status=400)

    # Contraseña → mínimo 6 caracteres
    if len(data['contrasena']) < 6:
        return JsonResponse({'status': 'error', 'message': 'La contraseña debe tener al menos 6 caracteres'}, status=400)

    # =========================
    # 🔹 EVITAR DUPLICADOS
    # =========================
    if Usuario.objects.filter(correo=data['correo']).exists():
        return JsonResponse({'status': 'error', 'message': 'Ya existe un usuario con ese correo'}, status=400)

    if Usuario.objects.filter(dni=data['dni']).exists():
        return JsonResponse({'status': 'error', 'message': 'Ya existe un usuario con ese DNI'}, status=400)

    # =========================
    # 🔹 REGLA: UN SOLO ADMINISTRADOR ACTIVO
    # =========================
    rol_id = data.get('rol') or data.get('rol_id')
    data['rol'] = rol_id if rol_id else None

    if rol_id:
        rol = Rol.objects.filter(pk=rol_id).first()
        if rol and rol.nombre.upper() == 'ADMINISTRADOR':
            if Usuario.objects.filter(rol__nombre__iexact='ADMINISTRADOR', estado='ACTIVO').exists():
                return JsonResponse({'status': 'error', 'message': 'Ya existe un administrador activo'}, status=400)

    # =========================
    # 🔹 HASH DE CONTRASEÑA
    # =========================
    data['contrasena'] = make_password(data['contrasena'])

    # =========================
    # 🔹 CREAR USUARIO
    # =========================
    try:
        usuario = Usuario.objects.create(
            nombre=data['nombre'],
            apellido=data['apellido'],
            dni=data['dni'],
            telefono=telefono,
            correo=data['correo'],
            contrasena=data['contrasena'],
            rol_id=rol_id,
            estado=data.get('estado', 'ACTIVO')
        )

        return JsonResponse({'status': 'ok', 'id': usuario.id})

    except Exception as e:
        return JsonResponse({'status': 'error', 'message': f'Error al crear el usuario: {str(e)}'}, status=500)

#CREAR CLIENTE DESDE TURNO PRESENCIAL
@api_view(['POST'])
@permission_classes([AllowAny])
def crear_cliente_desde_turno(request):
    """
    Endpoint específico para crear clientes desde el formulario de turnos presenciales.
    Retorna a la pantalla de turnos con el cliente ya seleccionado.
    """
    try:
        print("📋 Creando cliente desde formulario de turnos...")
        data = request.data
        print(f"📦 Datos recibidos: {data}")
        
        # =========================
        # 🔹 CAMPOS OBLIGATORIOS
        # =========================
        required_fields = ['nombre', 'apellido', 'dni', 'correo', 'contrasena']
        for field in required_fields:
            if not data.get(field):
                return Response({
                    'status': 'error',
                    'message': f'El campo {field} es obligatorio'
                }, status=status.HTTP_400_BAD_REQUEST)

        # =========================
        # 🔹 VALIDACIONES
        # =========================
        if not re.match(r'^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ ]{2,50}$', data['nombre']):
            return Response({'status': 'error', 'message': 'El nombre solo debe contener letras y espacios (2-50 caracteres)'}, status=400)

        if not re.match(r'^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ ]{2,50}$', data['apellido']):
            return Response({'status': 'error', 'message': 'El apellido solo debe contener letras y espacios (2-50 caracteres)'}, status=400)

        if not re.match(r'^\d{7,9}$', data['dni']):
            return Response({'status': 'error', 'message': 'El DNI debe contener solo números (7-9 dígitos)'}, status=400)

        telefono = data.get('telefono', '')
        if telefono and not re.match(r'^\+?\d{6,15}$', telefono):
            return Response({'status': 'error', 'message': 'El teléfono solo puede contener números y opcional "+" (6-15 dígitos)'}, status=400)

        if not re.match(r'^[\w\.-]+@[\w\.-]+\.\w+$', data['correo']):
            return Response({'status': 'error', 'message': 'Correo electrónico inválido'}, status=400)

        if len(data['contrasena']) < 6:
            return Response({'status': 'error', 'message': 'La contraseña debe tener al menos 6 caracteres'}, status=400)

        # =========================
        # 🔹 EVITAR DUPLICADOS
        # =========================
        if Usuario.objects.filter(correo=data['correo']).exists():
            return Response({'status': 'error', 'message': 'Ya existe un usuario con ese correo'}, status=400)

        if Usuario.objects.filter(dni=data['dni']).exists():
            return Response({'status': 'error', 'message': 'Ya existe un usuario con ese DNI'}, status=400)

        # =========================
        # 🔹 OBTENER ROL CLIENTE
        # =========================
        try:
            rol_cliente = Rol.objects.get(nombre__iexact='CLIENTE')
        except Rol.DoesNotExist:
            # Si no existe, crear el rol cliente
            rol_cliente = Rol.objects.create(
                nombre='CLIENTE',
                descripcion='Rol para clientes del sistema'
            )

        # =========================
        # 🔹 HASH DE CONTRASEÑA
        # =========================
        hashed_password = make_password(data['contrasena'])

        # =========================
        # 🔹 CREAR CLIENTE
        # =========================
        cliente = Usuario.objects.create(
            nombre=data['nombre'],
            apellido=data['apellido'],
            dni=data['dni'],
            telefono=telefono,
            correo=data['correo'],
            contrasena=hashed_password,
            rol=rol_cliente,
            estado='ACTIVO'
        )

        print(f"✅ Cliente creado exitosamente: ID={cliente.id}, Nombre={cliente.nombre} {cliente.apellido}")

        # =========================
        # 🔹 RETORNAR DATOS PARA REDIRECCIÓN
        # =========================
        return Response({
            'status': 'ok',
            'id': cliente.id,
            'nombre_completo': f"{cliente.nombre} {cliente.apellido}",
            'message': 'Cliente creado exitosamente. Serás redirigido al formulario de turnos.',
            'redirect_url': f'/turnos/presencial/registrar?nuevo_cliente_id={cliente.id}&nuevo_cliente_nombre={cliente.nombre}+{cliente.apellido}'
        })

    except Exception as e:
        print(f"❌ Error al crear cliente desde turno: {str(e)}")
        return Response({
            'status': 'error',
            'message': f'Error al crear el cliente: {str(e)}'
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    

@api_view(['POST'])
@permission_classes([AllowAny])
def login_auth(request):
    serializer = LoginSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    validated_data = serializer.validated_data
    correo = validated_data.get('username')
    contrasena = validated_data.get('password')

    user = authenticate(username=correo, password=contrasena)

    if user:
        token, created = Token.objects.get_or_create(user=user)
        
        # 🔥 REGISTRO BLINDADO DE AUDITORÍA (LOGIN) 🔥
        try:
            from .auditoria_service import AuditoriaService

            nombre_completo = f"{getattr(user, 'nombre', '')} {getattr(user, 'apellido', '')}".strip()
            if not nombre_completo:
                nombre_completo = getattr(user, 'correo', str(user))

            detalles_login = {
                'Mensaje del Sistema': {'tipo': 'VALOR', 'valor': f'El usuario {nombre_completo} inició sesión exitosamente.'}
            }

            auditoria = AuditoriaService.registrar(
                accion='LOGIN',
                modelo_afectado='SesionDeUsuario',
                objeto_id=user.pk,
                detalles=detalles_login,
                usuario=user,
            )
            print(f"✅ Auditoría LOGIN guardada perfecto! ID: {getattr(auditoria, 'id', 'N/A')}")
        except Exception as e:
            print("❌ ERROR EN AUDITORIA DE LOGIN:")
            import traceback
            traceback.print_exc()
                
        return Response({
            'status': 'ok',
            'message': 'Login exitoso',
            'token': token.key,
            'user_id': user.id,
            'nombre': getattr(user, 'nombre', ''),
            'apellido': getattr(user, 'apellido', ''),
            'rol': user.rol.nombre.upper() if getattr(user, 'rol', None) else 'SIN_ROL',
        })
    else:
        # 🔥 AUDITAR INTENTO DE LOGIN FALLIDO 🔥
        try:
            from .auditoria_service import AuditoriaService
            AuditoriaService.registrar(
                accion='LOGIN_FALLIDO',
                modelo_afectado='SesionDeUsuario',
                objeto_id=None,
                mensaje='Intento de inicio de sesión con credenciales inválidas',
                resultado='ERROR',
                contexto={'correo_intentado': correo},
                usuario=None,
            )
        except Exception as e:
            print("❌ ERROR EN AUDITORIA LOGIN FALLIDO:")
            import traceback
            traceback.print_exc()
        return Response({'error': 'Credenciales inválidas'}, status=401)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def verificar_sesion(request):
    """Valida que el token sea real y devuelve el rol. Usado por el frontend
    para confirmar sesiones antes de Checkout / Reserva de turno web."""
    return Response({
        'ok': True,
        'usuario_id': request.user.id,
        'rol': request.user.rol.nombre if hasattr(request.user, 'rol') and request.user.rol else None,
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def logout_view(request):
    try:
        # 🔥 FIX: Ya no usamos .username
        identificador = getattr(request.user, 'correo', str(request.user))
        print(f"--- 🚪 PROCESO DE LOGOUT INICIADO POR: {identificador} ---")

        # 🔥 REGISTRO BLINDADO DE AUDITORÍA (LOGOUT) 🔥
        try:
            from .auditoria_service import AuditoriaService

            user = request.user
            nombre_completo = f"{getattr(user, 'nombre', '')} {getattr(user, 'apellido', '')}".strip()
            if not nombre_completo:
                nombre_completo = identificador

            detalles_logout = {
                'Mensaje del Sistema': {'tipo': 'VALOR', 'valor': f'El usuario {nombre_completo} cerró sesión.'}
            }

            auditoria = AuditoriaService.registrar(
                accion='LOGOUT',
                modelo_afectado='SesionDeUsuario',
                objeto_id=user.pk,
                detalles=detalles_logout,
                usuario=user,
            )
            print(f"✅ Auditoría LOGOUT guardada perfecto! ID: {getattr(auditoria, 'id', 'N/A')}")
        except Exception as e:
            print("❌ ERROR EN AUDITORIA DE LOGOUT:")
            import traceback
            traceback.print_exc()

        if hasattr(request.user, 'auth_token'):
            request.user.auth_token.delete()
            print("✅ Token destruido con éxito.")
            
        return Response({'message': 'Chau!'})
    except Exception as e:
        print(f"❌ ERROR GENERAL LOGOUT: {e}")
        return Response({'error': str(e)}, status=500)
    
@api_view(['POST', 'PATCH', 'PUT'])
@permission_classes([IsAuthenticated])
def editar_usuario(request, pk):
    try:
        # 1. Seguridad: Obtener usuario
        usuario = Usuario.objects.get(pk=pk)
        
        # Saber si el que está haciendo la petición es un Administrador
        es_admin = request.user.is_staff or (request.user.rol and request.user.rol.nombre.upper() in ['ADMINISTRADOR', 'ADMIN'])
        
        # Regla: Solo puedes editar tu propio usuario, a menos que seas Admin
        if request.user.id != usuario.id and not es_admin:
            return JsonResponse({'status': 'error', 'message': 'No tenés permiso para editar este usuario'}, status=403)

        # 2. Parsear datos
        if request.content_type == 'application/json':
            data = json.loads(request.body)
        else:
            data = request.POST.copy() 

        print(f"🔄 Editando Usuario {pk}. Datos recibidos:", data)

        # 3. LÓGICA CAMBIO DE CONTRASEÑA (REFACTORIZADA)
        contrasena_nueva = data.get('contrasena_nueva')
        contrasena_actual = data.get('contrasena_actual')

        if contrasena_nueva:
            # Si el usuario se está editando a SÍ MISMO
            if request.user.id == usuario.id:
                if not contrasena_actual:
                    return JsonResponse({'status': 'error', 'message': 'Para cambiar tu contraseña, debés ingresar la actual.'}, status=400)
                
                # Chequeamos AMBAS columnas porque la BD tiene las dos
                pass_valida_en_contrasena = check_password(contrasena_actual, usuario.contrasena)
                pass_valida_en_password = usuario.check_password(contrasena_actual)
                
                if not (pass_valida_en_contrasena or pass_valida_en_password):
                    return JsonResponse({'status': 'error', 'message': 'La contraseña actual es incorrecta.'}, status=400)

            # Si soy ADMIN editando a OTRO, forzamos el reset sin pedir la actual
            elif es_admin and not contrasena_actual:
                print(f"⚠️ ADMIN está forzando el cambio de password para el usuario {usuario.id}")
            
            # Si pasó las validaciones (ya sea por ser Admin o por poner bien la clave actual), seteamos la nueva
            hash_nuevo = make_password(contrasena_nueva)
            usuario.contrasena = hash_nuevo
            usuario.password = hash_nuevo

        # 4. CAMPOS PÚBLICOS (Cualquiera puede editar su propia data)
        if 'nombre' in data: usuario.nombre = data['nombre']
        if 'apellido' in data: usuario.apellido = data['apellido']
        if 'telefono' in data: usuario.telefono = data['telefono']
        if 'dni' in data: usuario.dni = data['dni']
        if 'correo' in data: usuario.correo = data['correo']
        
        # 5. CAMPOS RESTRINGIDOS (Solo Admin)
        if es_admin:
            if 'rol' in data: usuario.rol_id = data['rol']
            if 'estado' in data: usuario.estado = data['estado']

        usuario.save()
        
        # Truco: Si el cliente se cambió el nombre, actualizamos la respuesta para que el Front lo sepa
        return JsonResponse({
            'status': 'ok', 
            'id': usuario.id, 
            'message': 'Perfil actualizado correctamente',
            'user': {
                'nombre': usuario.nombre,
                'apellido': usuario.apellido,
                'correo': usuario.correo
            }
        })

    except Usuario.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Usuario no encontrado'}, status=404)
        
    except IntegrityError as e:
        error_str = str(e).lower()
        print(f"⚠️ Error de Integridad BD: {error_str}")
        if 'correo' in error_str or 'email' in error_str:
            return JsonResponse({'status': 'error', 'message': 'Ese correo ya está registrado por otro usuario.'}, status=400)
        elif 'dni' in error_str:
            return JsonResponse({'status': 'error', 'message': 'Ese DNI ya está registrado en el sistema.'}, status=400)
        else:
            return JsonResponse({'status': 'error', 'message': 'El DNI o Correo ingresado ya existe.'}, status=400)
            
    except Exception as e:
        print(f"❌ Error editar_usuario: {e}")
        return JsonResponse({'status': 'error', 'message': 'Ocurrió un error en el servidor'}, status=500)
    
@csrf_exempt
def eliminar_usuario(request, pk):
    usuario = get_object_or_404(Usuario, pk=pk)
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)

    try:
        usuario.estado = 'INACTIVO'
        usuario.save()
        return JsonResponse({'status': 'ok', 'message': 'Usuario desactivado correctamente'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)

@csrf_exempt
def activar_usuario(request, pk):
    usuario = get_object_or_404(Usuario, pk=pk)
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)

    try:
        usuario.estado = 'ACTIVO'
        usuario.save()
        return JsonResponse({'status': 'ok', 'message': 'Usuario activado correctamente'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)


# ================================
# Clientes Autocomplete
# ================================
def ClienteAutocomplete(request):
    term = request.GET.get('q', '').strip()

    if not term:
        return JsonResponse({'results': []})

    # Roles que pueden reservar turnos (clientes + empleados)
    roles_permitidos = ['cliente', 'peluquero', 'recepcionista', 'admin']

    # Buscar usuarios activos cuyo nombre, apellido o dni coincida
    usuarios = Usuario.objects.filter(
        estado='ACTIVO'
    ).filter(
        Q(nombre__icontains=term) |
        Q(apellido__icontains=term) |
        Q(dni__icontains=term)
    ).filter(
        Q(rol__nombre__iexact='cliente') |
        Q(rol__nombre__iexact='peluquero') |
        Q(rol__nombre__iexact='recepcionista') |
        Q(rol__nombre__iexact='admin')
    )

    # Preparar datos para JSON
    data = [
        {
            'id': u.id,
            'nombre': f"{u.nombre} {u.apellido}",
            'dni': u.dni,
            'rol': u.rol.nombre if u.rol else 'Sin rol'
        }
        for u in usuarios
    ]

    return JsonResponse({'results': data})

# ================================
# Servicios
# ================================
@api_view(['GET'])
@permission_classes([AllowAny])
def listado_servicios(request):
    query = request.GET.get('q', '')
    
    servicios = Servicio.objects.all().order_by('-id') 

    if query:
        servicios = servicios.filter(nombre__icontains=query)

    data = []
    for s in servicios:
        data.append({
            'id': s.id,
            'nombre': s.nombre,
            'precio': s.precio,
            'duracion': s.duracion,
            'porcentaje_comision': s.porcentaje_comision,  # ✅ AGREGAR ESTO
            'categoria': s.categoria.id if s.categoria else None,
            'categoria_nombre': s.categoria.nombre if s.categoria else 'General',
            'descripcion': s.descripcion if hasattr(s, 'descripcion') else '',
            'activo': s.activo
        })
    
    return JsonResponse(data, safe=False)

@csrf_exempt
def crear_servicio(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)

    try:
        data = json.loads(request.body)
        nombre = data.get('nombre', '').strip()
        precio = data.get('precio')
        duracion = data.get('duracion', 20)
        
        # Validación robusta de categoría
        categoria_id = data.get('categoria')
        if categoria_id == "": 
            categoria_id = None
        
        # Validar campos obligatorios
        if not nombre or precio is None:
            return JsonResponse({'status': 'error', 'message': 'Faltan campos obligatorios'}, status=400)

        # Validar duplicados (Ignora mayúsculas/minúsculas)
        if Servicio.objects.filter(nombre__iexact=nombre).exists():
            return JsonResponse({'status': 'error', 'message': 'El servicio ya existe'}, status=400)

        # Buscar instancia de categoría
        categoria = None
        if categoria_id:
            categoria = CategoriaServicio.objects.filter(pk=categoria_id).first()

        # Crear servicio
        servicio = Servicio.objects.create(
            nombre=nombre,
            precio=precio,
            duracion=duracion,
            categoria=categoria,
            descripcion=data.get('descripcion', ''),
            porcentaje_comision=data.get('porcentaje_comision', 0)
        )

        return JsonResponse({'status': 'ok', 'id': servicio.id})

    except Exception as e:
        return JsonResponse({'status': 'error', 'message': f'Error interno: {str(e)}'}, status=400)

# 2. CAMBIAR ESTADO (Sirve para Activar y Desactivar)
@api_view(['POST'])
@permission_classes([AllowAny])
def cambiar_estado_servicio(request, pk):
    try:
        servicio = Servicio.objects.get(pk=pk)
        
        # ✅ INTERRUPTOR: Si es True pasa a False, si es False pasa a True
        servicio.activo = not servicio.activo 
        servicio.save()
        
        estado_nuevo = "activado" if servicio.activo else "desactivado"
        return JsonResponse({'status': 'ok', 'message': f'Servicio {estado_nuevo}', 'activo': servicio.activo})
        
    except Servicio.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'No encontrado'}, status=404)

@api_view(['GET'])
@permission_classes([AllowAny])
def obtener_servicio(request, pk):
    try:
        s = Servicio.objects.get(pk=pk)
        data = {
            'id': s.id,
            'nombre': s.nombre,
            'precio': s.precio,
            'duracion': s.duracion,
            'categoria': s.categoria.id if s.categoria else None,
            'categoria_nombre': s.categoria.nombre if s.categoria else None,
            # Aseguramos que la descripción viaje
            'descripcion': s.descripcion if hasattr(s, 'descripcion') else ''
        }
        return JsonResponse(data)
    except Servicio.DoesNotExist:
        return JsonResponse({'error': 'Servicio no encontrado'}, status=404)

@csrf_exempt
def editar_servicio(request, pk):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)

    servicio = Servicio.objects.filter(pk=pk).first()
    if not servicio:
        return JsonResponse({'status': 'error', 'message': 'Servicio no encontrado'}, status=404)

    try:
        data = json.loads(request.body)
        nombre = data.get('nombre', '').strip()
        
        # Validar nombre duplicado (excluyendo el actual y case-insensitive)
        if nombre and Servicio.objects.filter(nombre__iexact=nombre).exclude(pk=pk).exists():
            return JsonResponse({'status': 'error', 'message': 'Ya existe un servicio con ese nombre'}, status=400)

        # Actualizar campos simples
        if nombre: servicio.nombre = nombre
        if 'precio' in data: servicio.precio = data['precio']
        if 'duracion' in data: servicio.duracion = data['duracion']
        if 'descripcion' in data: servicio.descripcion = data['descripcion']
        if 'porcentaje_comision' in data: servicio.porcentaje_comision = data['porcentaje_comision']

        # Actualizar Categoría
        if 'categoria' in data:
            cat_id = data['categoria']
            if cat_id in [None, ""]:
                servicio.categoria = None
            else:
                servicio.categoria = CategoriaServicio.objects.filter(pk=cat_id).first()
        
        servicio.save()

        return JsonResponse({'status': 'ok', 'id': servicio.id})

    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
    
@api_view(['POST']) # O @csrf_exempt si no usas DRF en este
@permission_classes([AllowAny])
def eliminar_servicio(request, pk):
    try:
        servicio = Servicio.objects.get(pk=pk)
        
        # ✅ SOFT DELETE: Lo marcamos como inactivo
        servicio.activo = False 
        servicio.save()
        
        return JsonResponse({'status': 'ok', 'message': 'Servicio desactivado'})
    except Servicio.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'No encontrado'}, status=404)


# ================================
# Productos
# ================================
@csrf_exempt
def listado_productos(request):
    if request.method != 'GET':
        return JsonResponse({'error': 'Método no permitido'}, status=405)

    productos = Producto.objects.select_related('categoria').all()
    data = [
        {
            'id': p.id,
            'nombre': p.nombre,
            'precio': float(p.precio),
            'stock_actual': p.stock_actual,  # ✅ CORREGIR: usar stock_actual
            'categoria': p.categoria.nombre if p.categoria else None,
            'categoria_id': p.categoria.id if p.categoria else None  # ✅ AGREGAR
        } for p in productos
    ]
    return JsonResponse(data, safe=False)

# En usuarios/views.py

def disparar_alerta_stock(producto):
    """
    Encola la licitación por email apenas el stock queda en/bajo el mínimo.
    La tarea ya tiene protección anti-duplicados; acá además evitamos encolar
    innecesariamente si hay una solicitud PENDIENTE para el producto.
    """
    if producto.estado != 'ACTIVO':
        return False
    if producto.stock_minimo is None or producto.stock_actual is None:
        return False
    if producto.stock_actual > producto.stock_minimo:
        return False

    from .models import SolicitudPresupuesto
    if SolicitudPresupuesto.objects.filter(producto=producto, estado='PENDIENTE').exists():
        return False

    from .tasks import procesar_alertas_stock_proveedores
    procesar_alertas_stock_proveedores.delay(producto.id)
    print(f"Reposición encolada para {producto.nombre} (stock {producto.stock_actual} <= mínimo {producto.stock_minimo})")
    return True


class ProductoListCreateAPIView(generics.ListCreateAPIView):
    queryset = Producto.objects.select_related('categoria', 'marca').prefetch_related('proveedores').all()
    serializer_class = ProductoSerializer
    # pagination_class = None  <-- Opcional, si querés que el dropdown traiga todo de una vez

    def get_queryset(self):
        queryset = super().get_queryset()
        
        # Filtro por nombre
        nombre = self.request.query_params.get('nombre')
        if nombre:
            queryset = queryset.filter(nombre__icontains=nombre)

        # Filtro por categoría
        categoria_id = self.request.query_params.get('categoria')
        if categoria_id:
            try:
                queryset = queryset.filter(categoria_id=int(categoria_id))
            except ValueError:
                pass
        
        # 🔥 NUEVO FILTRO: Estado (para el dropdown de precios)
        estado = self.request.query_params.get('estado')
        if estado:
             queryset = queryset.filter(estado__iexact=estado) # 'ACTIVO' o 'activo'

        return queryset

class ProductoRetrieveUpdateDestroyAPIView(generics.RetrieveUpdateDestroyAPIView):
    """Para ver, editar y eliminar productos individuales"""
    queryset = Producto.objects.select_related('categoria', 'marca').prefetch_related('proveedores').all()
    serializer_class = ProductoSerializer
    permission_classes = [AllowAny]  # Temporal para testing

    def perform_update(self, serializer):
        producto = serializer.save()
        disparar_alerta_stock(producto)

@api_view(['GET'])
def productos_mas_vendidos(request):
    """
    Devuelve los productos más vendidos según el historial REAL de ventas
    (cantidad sumada de DetalleVenta, excluyendo ventas anuladas).
    """
    if request.method != 'GET':
        return JsonResponse({'error': 'Método no permitido'}, status=405)

    try:
        try:
            limite = max(1, min(int(request.GET.get('limite', 6)), 12))
        except (TypeError, ValueError):
            limite = 6

        filas = (
            DetalleVenta.objects
            .filter(venta__anulada=False, producto__isnull=False)
            .values('producto_id')
            .annotate(total_vendido=Sum('cantidad'))
            .order_by('-total_vendido')[:limite]
        )

        ids = [f['producto_id'] for f in filas]
        vendidos_map = {f['producto_id']: f['total_vendido'] for f in filas}

        productos = Producto.objects.select_related('categoria').filter(id__in=ids)
        data = ProductoSerializer(productos, many=True, context={'request': request}).data
        for item in data:
            item['total_vendido'] = vendidos_map.get(item['id'], 0)

        data.sort(key=lambda p: p['total_vendido'], reverse=True)
        return JsonResponse(data, safe=False)
    except Exception as e:
        print("❌ Error en productos_mas_vendidos:", e)
        return JsonResponse({'error': str(e)}, status=500)

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def ajustar_stock_manual(request, producto_id):
    try:
        producto = get_object_or_404(Producto, id=producto_id)
        nuevo_stock = request.data.get('nuevo_stock')
        motivo = request.data.get('motivo')

        if nuevo_stock is None or int(nuevo_stock) < 0:
            return Response({'error': 'Stock inválido.'}, status=400)
        if not motivo or len(motivo.strip()) < 5:
            return Response({'error': 'Debe ingresar un motivo válido.'}, status=400)

        stock_anterior = producto.stock_actual
        
        # El ajuste manual se audita con su propia acción AJUSTE_STOCK (más rica
        # que el EDITAR automático). Deshabilitamos el signal para esta instancia.
        producto._disable_audit = True
        producto.stock_actual = int(nuevo_stock)
        producto.save(update_fields=['stock_actual'])

        # Guardamos en HistorialStock (Ajuste Manual)
        HistorialStock.objects.create(
            producto=producto,
            cantidad_anterior=stock_anterior,
            cantidad_nueva=int(nuevo_stock),
            motivo=motivo,
            usuario=request.user,
            tipo_ajuste='AJUSTE_MANUAL'  # <-- Guardamos el tipo
        )

        from .auditoria_service import AuditoriaService

        AuditoriaService.registrar(
            accion='AJUSTE_STOCK',
            modelo_afectado='Producto',
            objeto_id=producto.id,
            detalles={
                'cambios': {
                    'stock_fisico': {'anterior': stock_anterior, 'nuevo': int(nuevo_stock)}
                },
                'motivo_ajuste': motivo
            },
            usuario=request.user,
            contexto={'motivo': motivo, 'stock_anterior': stock_anterior, 'nuevo_stock': int(nuevo_stock)},
        )

        disparar_alerta_stock(producto)

        return Response({'message': 'Stock actualizado.', 'nuevo_stock': int(nuevo_stock)}, status=200)

    except Exception as e:
        return Response({'error': str(e)}, status=400)
    
# ================================
# Peluqueros
# ================================
@csrf_exempt
def listado_peluqueros(request):
    if request.method != 'GET':
        return JsonResponse({'error': 'Método no permitido'}, status=405)
    
    try:
        rol_peluquero = Rol.objects.get(nombre__iexact='Peluquero')
    except Rol.DoesNotExist:
        return JsonResponse([], safe=False)  # Si no hay peluquero definido

    peluqueros = Usuario.objects.filter(rol=rol_peluquero, estado='ACTIVO')
    data = [{'id': p.id, 'nombre': f'{p.nombre} {p.apellido}'} for p in peluqueros]
    return JsonResponse(data, safe=False)


# ================================
# Turnos
# ================================
# ================================================================
# FUNCIÓN DE LIMPIEZA AUTOMÁTICA 
# ================================================================
def sanear_turnos_vencidos():
    """
    Revisa si hay turnos 'CONFIRMADOS' que ya pasaron y los pasa a 'COMPLETADO'.
    Se ejecuta automáticamente al listar los turnos.
    """
    try:
        ahora = timezone.now()
        
        # 1. Turnos de días ANTERIORES a hoy que quedaron colgados
        # (Si la fecha es menor a hoy y sigue confirmado, ya fue, se completó)
        count_ayer = Turno.objects.filter(
            estado='CONFIRMADO',
            fecha__lt=ahora.date()
        ).update(estado='COMPLETADO')

        # 2. Turnos de HOY que ya terminaron (hace más de 30 min)
        turnos_hoy = Turno.objects.filter(
            estado='CONFIRMADO',
            fecha=ahora.date()
        ).prefetch_related('servicios')

        for t in turnos_hoy:
            # Calcular duración
            duracion = sum(s.duracion for s in t.servicios.all())
            if duracion == 0: duracion = 30 # Default por si acaso
            
            # Hora fin estimada
            inicio_dt = datetime.combine(t.fecha, t.hora)
            inicio_dt = timezone.make_aware(inicio_dt)
            
            # Le damos 30 minutos de tolerancia después de que termina teóricamente
            fin_con_tolerancia = inicio_dt + timedelta(minutes=duracion + 30)

            if ahora > fin_con_tolerancia:
                t.estado = 'COMPLETADO'
                t.save() # Al guardar dispara la creación de venta si tenés esa lógica en el modelo
                
    except Exception as e:
        print(f"⚠️ Error en saneamiento automático: {e}")

# ============================================================================
# ✅ CREAR TURNO - FUNCIÓN COMPLETA CORREGIDA
# ============================================================================
@api_view(['POST'])
@permission_classes([AllowAny])
def crear_turno(request):
    print(f"\n🚀 --- INICIO CREAR TURNO ---")
    print(f"📦 DATA RECIBIDA: {request.data}")
    
    try:
        data = request.data
        canal = data.get('canal', 'WEB')
        medio_pago = data.get('medio_pago', 'EFECTIVO')
        
        # 🛑 CHEQUEO DE CAJA OBLIGATORIO (SOLO PARA TURNOS PRESENCIALES)
        sesion_abierta = None
        if canal == 'PRESENCIAL':
            sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
            if not sesion_abierta:
                return Response(
                    {"error": "Debe abrir una caja antes de registrar y cobrar un turno en el local."}, 
                    status=status.HTTP_400_BAD_REQUEST
                )

        # 🔥 DEBUG: Verificar si viene cupón
        print(f"🎟️ CUPÓN EN DATA: {data.get('cup_codigo')}")
        
        # ---------------------------------------------------------
        # 1. IDENTIFICACIÓN DEL CLIENTE Y CANAL
        # ---------------------------------------------------------
        cliente = None
        
        # Caso 1: Presencial (desde admin)
        if canal == 'PRESENCIAL':
            cliente_id = data.get('cliente_id') or data.get('cliente')
            if not cliente_id:
                return Response({'status': 'error', 'message': "Falta seleccionar cliente."}, status=400)
            try:
                cliente = Usuario.objects.get(pk=cliente_id)
            except Usuario.DoesNotExist:
                return Response({'status': 'error', 'message': "Cliente no encontrado"}, status=400)
        
        # Caso 2: Canal WEB exige autenticación real (token válido)
        elif canal == 'WEB' and request.user.is_authenticated:
            cliente = request.user

        # Caso 3: Canal WEB sin sesión → PROHIBIDO (no se acepta cliente_id ajeno)
        elif canal == 'WEB':
            return Response({'status': 'error', 'message': "Debes iniciar sesión para reservar tu turno."}, status=401)

        # Caso 4: Otros canales autenticados
        elif request.user.is_authenticated:
            cliente = request.user

        # Caso 5: Por ID (canales internos/legacy)
        elif data.get('cliente_id'):
            try:
                cliente = Usuario.objects.get(pk=data.get('cliente_id'))
            except Usuario.DoesNotExist:
                return Response({'status': 'error', 'message': "Cliente no encontrado"}, status=400)

        if not cliente:
            return Response({'status': 'error', 'message': "Debes iniciar sesión o indicar el cliente."}, status=401)
        
        print(f"✅ Cliente identificado: {cliente.nombre} {cliente.apellido} (ID: {cliente.id})")
        
        # ---------------------------------------------------------
        # 2. DATOS BÁSICOS
        # ---------------------------------------------------------
        peluquero_id = data.get('peluquero_id')
        servicios_ids = data.get('servicios_ids', [])
        fecha_str = data.get('fecha')
        hora_str = data.get('hora')
        silla_id = data.get('silla_id') or data.get('silla')  # 🔥 ACEPTA AMBOS NOMBRES
        
        if not all([peluquero_id, fecha_str, hora_str, servicios_ids]):
            return Response({'status': 'error', 'message': "Faltan datos obligatorios."}, status=400)
        
        # Normalizar hora (HH:MM)
        if len(hora_str) > 5:
            hora_str = hora_str[:5]
        
        try:
            fecha_obj = datetime.strptime(fecha_str, "%Y-%m-%d").date()
            hora_obj = datetime.strptime(hora_str, "%H:%M").time()
        except ValueError as e:
            return Response({'status': 'error', 'message': f"Formato fecha/hora inválido: {e}"}, status=400)
        
        peluquero = get_object_or_404(Usuario, pk=peluquero_id)
        servicios = Servicio.objects.filter(pk__in=servicios_ids)
        
        if not servicios.exists():
            return Response({'status': 'error', 'message': "Servicios no válidos"}, status=400)

        # ---------------------------------------------------------
        # 2.5. VALIDACIÓN HORARIO DE ATENCIÓN
        # ---------------------------------------------------------
        duracion_total = sum(s.duracion for s in servicios) or 30
        dia_semana = fecha_obj.weekday()
        horarios = get_horarios_cache()
        horario_dia = next((h for h in horarios if h['dia_semana'] == dia_semana), None)

        if not horario_dia or not horario_dia['trabaja']:
            return Response({
                'status': 'error',
                'code': 'FUERA_HORARIO_ATENCION',
                'message': 'El local no atiende ese día de la semana.'
            }, status=400)

        hora_inicio_dt = datetime.combine(fecha_obj, hora_obj)
        hora_fin_dt = hora_inicio_dt + timedelta(minutes=duracion_total)

        def en_rango_valido(apertura, cierre):
            if not apertura or not cierre:
                return False
            apertura_dt = datetime.combine(fecha_obj, apertura)
            cierre_dt = datetime.combine(fecha_obj, cierre)
            return apertura_dt <= hora_inicio_dt and hora_fin_dt <= cierre_dt

        if not (en_rango_valido(horario_dia['hora_apertura_manana'], horario_dia['hora_cierre_manana']) or
                en_rango_valido(horario_dia['hora_apertura_tarde'], horario_dia['hora_cierre_tarde'])):
            return Response({
                'status': 'error',
                'code': 'FUERA_HORARIO_ATENCION',
                'message': 'El turno excede el horario de atención. Verificá que la hora de inicio y la duración del servicio quepan dentro del horario laboral.'
            }, status=400)

        # ---------------------------------------------------------
        # 2.6. VALIDACIÓN: EL CLIENTE YA TIENE TURNO A ESTA HORA?
        # ---------------------------------------------------------
        ya_tiene_turno = Turno.objects.filter(
            fecha=fecha_obj,
            hora=hora_obj,
            cliente=cliente,
            estado__in=['RESERVADO', 'COMPLETADO']
        ).exclude(estado='CANCELADO').exists()
        
        if ya_tiene_turno:
            print(f"❌ Bloqueado: El cliente {cliente.nombre} ya tiene un turno a las {hora_str}")
            return Response({
                'status': 'error', 
                'code': 'CLIENTE_YA_TIENE_TURNO',
                'error': "Ya tienes un turno reservado para esta misma fecha y hora.",
                'message': "Ya tienes un turno reservado para esta misma fecha y hora."
            }, status=400)
        
        # ---------------------------------------------------------
        # 3. VALIDACIÓN DE DISPONIBILIDAD DEL PELUQUERO
        # ---------------------------------------------------------
        duracion_total = sum(s.duracion for s in servicios) or 30
        inicio_nuevo = datetime.combine(fecha_obj, hora_obj)
        fin_nuevo = inicio_nuevo + timedelta(minutes=duracion_total)
        
        # Buscar turnos SOLO de esa fecha y ese peluquero
        turnos_existentes = Turno.objects.filter(
            fecha=fecha_obj,
            peluquero=peluquero,
            estado__in=['RESERVADO', 'COMPLETADO']
        ).exclude(estado='CANCELADO')
        
        for t in turnos_existentes:
            duracion_t = getattr(t, 'duracion_total', 0)
            if not duracion_t and t.servicios.exists():
                duracion_t = sum(s.duracion for s in t.servicios.all())
            if not duracion_t:
                duracion_t = 30
            
            t_inicio = datetime.combine(t.fecha, t.hora)
            t_fin = t_inicio + timedelta(minutes=duracion_t)
            
            if inicio_nuevo < t_fin and fin_nuevo > t_inicio:
                return Response({
                    'status': 'error',
                    'code': 'PELUQUERO_OCUPADO',
                    'message': f'Horario ocupado. Se cruza con turno de {t.hora} a {t_fin.time()}.'
                }, status=400)
        
        # ---------------------------------------------------------
        # 4. 🔥 VALIDACIÓN Y ASIGNACIÓN DE SILLA
        # ---------------------------------------------------------
        silla_asignada = None
        if silla_id:
            try:
                silla_asignada = Silla.objects.get(pk=silla_id, activa=True)
                print(f"🪑 Silla seleccionada manualmente: {silla_asignada.nombre} (ID: {silla_asignada.id})")
            except Silla.DoesNotExist:
                return Response({
                    'status': 'error',
                    'message': "La silla seleccionada no existe o está inactiva."
                }, status=400)
            
            # Verificar que la silla esté libre en ese horario
            turnos_silla = Turno.objects.filter(
                fecha=fecha_obj,
                silla=silla_asignada,
                estado__in=['RESERVADO', 'COMPLETADO']
            ).exclude(estado='CANCELADO')
            
            for t in turnos_silla:
                duracion_t = getattr(t, 'duracion_total', 0)
                if not duracion_t and t.servicios.exists():
                    duracion_t = sum(s.duracion for s in t.servicios.all())
                if not duracion_t:
                    duracion_t = 30
                
                t_inicio = datetime.combine(t.fecha, t.hora)
                t_fin = t_inicio + timedelta(minutes=duracion_t)
                
                if inicio_nuevo < t_fin and fin_nuevo > t_inicio:
                    return Response({
                        'status': 'error',
                        'code': 'SILLA_OCUPADA',
                        'message': f"La silla {silla_asignada.nombre} ya está ocupada en ese horario."
                    }, status=400)
        else:
            # 🔥 Asignación automática: buscar la primera silla activa que esté libre
            sillas_libres = []
            for silla in Silla.objects.filter(activa=True):
                turnos_silla = Turno.objects.filter(
                    fecha=fecha_obj,
                    silla=silla,
                    estado__in=['RESERVADO', 'COMPLETADO']
                ).exclude(estado='CANCELADO')
                
                ocupada = False
                for t in turnos_silla:
                    duracion_t = getattr(t, 'duracion_total', 0)
                    if not duracion_t and t.servicios.exists():
                        duracion_t = sum(s.duracion for s in t.servicios.all())
                    if not duracion_t:
                        duracion_t = 30
                    
                    t_inicio = datetime.combine(t.fecha, t.hora)
                    t_fin = t_inicio + timedelta(minutes=duracion_t)
                    
                    if inicio_nuevo < t_fin and fin_nuevo > t_inicio:
                        ocupada = True
                        break
                
                if not ocupada:
                    sillas_libres.append(silla)
            
            # 🔥 REGLA FINAL: un turno SIEMPRE necesita una silla. Si no hay ninguna
            # libre en ese horario, se RECHAZA la reserva (nunca crear con silla=None).
            if sillas_libres:
                silla_asignada = sillas_libres[0]  # Elegir la primera libre
                print(f"🪑 Silla asignada automáticamente: {silla_asignada.nombre} (ID: {silla_asignada.id})")
            else:
                print(f"❌ No hay sillas libres en este horario. Rechazando turno.")
                return Response({
                    'status': 'error',
                    'code': 'SIN_SILLA_DISPONIBLE',
                    'message': 'No hay puestos de trabajo disponibles en este horario (Local lleno).'
                }, status=400)
        
        # ---------------------------------------------------------
        # 5. LIMPIEZA ZOMBIES
        # ---------------------------------------------------------
        Turno.objects.filter(
            fecha=fecha_obj, hora=hora_obj, peluquero=peluquero, oferta_activa=True
        ).update(estado='CANCELADO', oferta_activa=False)
        
        # ---------------------------------------------------------
        # 6. 🔥 CÁLCULOS CON CUPÓN
        # ---------------------------------------------------------
        monto_total_original = sum(float(s.precio) for s in servicios)
        monto_final = monto_total_original
        descuento_aplicado = 0.0
        cupon_usado = None
        
        cup_codigo = data.get('cup_codigo') or data.get('cupon_codigo') or data.get('cupon')
        
        if cup_codigo:
            print(f"🎟️ PROCESANDO CUPÓN: {cup_codigo}")
            
            try:
                from .models import PromocionReactivacion
                
                codigo_normalizado = str(cup_codigo).strip().upper()
                
                cupon = PromocionReactivacion.objects.filter(
                    codigo=codigo_normalizado,
                    cliente=cliente,
                    estado='ACTIVA'
                ).first()
                
                if cupon:
                    if cupon.fecha_vencimiento and cupon.fecha_vencimiento.date() < timezone.now().date():
                        print(f"❌ Cupón vencido: {cupon.codigo}")
                    elif not cupon.esta_vigente:
                        print(f"❌ Cupón no vigente: {cupon.codigo}")
                    else:
                        descuento_porcentaje = float(cupon.descuento_porcentaje)
                        descuento_aplicado = monto_total_original * (descuento_porcentaje / 100)
                        monto_final = monto_total_original - descuento_aplicado
                        cupon_usado = cupon
                        
                        print(f"✅ DESCUENTO APLICADO: {descuento_porcentaje}%")
                        print(f"💰 Monto original: ${monto_total_original:.2f}")
                        print(f"💰 Descuento: ${descuento_aplicado:.2f}")
                        print(f"💰 Monto final: ${monto_final:.2f}")
                else:
                    print(f"❌ Cupón no encontrado o no corresponde al cliente: {codigo_normalizado}")
                    
            except Exception as e:
                print(f"⚠️ Error al procesar cupón: {str(e)}")
                traceback.print_exc()
        
        # ---------------------------------------------------------
        # 7. CALCULAR PAGO
        # ---------------------------------------------------------
        tipo_pago = data.get('tipo_pago', 'SENA_50')
        monto_seña_declarado = monto_final * 0.5 if tipo_pago == 'SENA_50' else monto_final

        codigo_transaccion = data.get('codigo_transaccion')
        entidad_pago = data.get('entidad_pago')
        mp_payment_id = data.get('mp_payment_id')
        pago_uuid = data.get('pago_uuid')

        # 💳 PAGO MIXTO (EFECTIVO + MERCADO PAGO): misma filosofía del POS.
        # La suma de las partes debe cubrir EXACTAMENTE el monto a cobrar.
        es_mixto = bool(data.get('pago_mixto')) or (str(medio_pago).upper() == 'MIXTO')
        monto_mp = None
        monto_efectivo = None
        if es_mixto:
            try:
                monto_mp = Decimal(str(data.get('monto_mp') or 0))
                monto_efectivo = Decimal(str(data.get('monto_efectivo') or 0))
            except (TypeError, ValueError, InvalidOperation):
                monto_mp = monto_efectivo = Decimal('0')
            monto_a_cobrar = Decimal(str(monto_seña_declarado))
            if monto_mp <= 0 or monto_efectivo < 0 or abs((monto_mp + monto_efectivo) - monto_a_cobrar) > Decimal('0.01'):
                return Response({
                    'status': 'error',
                    'error': 'Pago mixto inválido: el efectivo y el QR deben cubrir exactamente el monto a cobrar.'
                }, status=400)

        # 🔒 Si el cliente pagó con QR de Mercado Pago (pago_uuid de un PagoTemporal APROBADO),
        # el pago aprobado es la FUENTE DE LA VERDAD: derivamos tipo/medio/montos reales
        # y NO confiamos en lo que el frontend declare (evita cambiar SEÑA<->TOTAL tras aprobar).
        if pago_uuid:
            from .models import PagoTemporal
            pago_temp = PagoTemporal.objects.filter(uid=pago_uuid, pagado=True, usado=False).first()
            if not pago_temp:
                return Response({'status': 'error', 'error': 'Pago no encontrado o ya utilizado'}, status=400)
            monto_mp_declarado = monto_mp if es_mixto else Decimal(str(monto_seña_declarado))
            if Decimal(str(pago_temp.monto)) < (monto_mp_declarado - Decimal('0.01')):
                return Response({'status': 'error', 'error': f'El monto del pago (${pago_temp.monto}) no cubre lo que se quiere cobrar (${monto_mp_declarado})'}, status=400)
            mp_payment_id = pago_temp.mp_payment_id
            medio_pago = 'MERCADO_PAGO'
            if es_mixto:
                # El mixto cubre íntegramente el monto declarado (seña o total): se respeta el tipo elegido
                monto_seña = monto_seña_declarado
                entidad_pago = 'MIXTO'
                # Sub-método del restante (misma filosofía del POS: MERCADOPAGO_QR / MERCADOPAGO_ALIAS)
                forma_mp = str(data.get('entidad_pago') or 'MERCADOPAGO_QR').upper()
                if forma_mp not in ('MERCADOPAGO_QR', 'MERCADOPAGO_ALIAS'):
                    forma_mp = 'MERCADOPAGO_QR'
                codigo_transaccion = f"{forma_mp}:{float(monto_mp):.2f}|EFECTIVO:{float(monto_efectivo):.2f}"
            else:
                monto_aprobado = Decimal(str(pago_temp.monto))
                if monto_aprobado >= Decimal(str(monto_final)):
                    tipo_pago = 'TOTAL'
                    monto_seña = monto_final
                else:
                    tipo_pago = 'SENA_50'
                    monto_seña = monto_aprobado
            pago_temp.usado = True
            pago_temp.save()
        else:
            monto_seña = monto_seña_declarado
            if es_mixto:
                # Mixto SIN QR aprobado: el restante se cobra por ALIAS (confirmado por el cajero,
                # exactamente igual que en el POS). No se exige mp_payment_id: la confirmación del
                # alias es la que respalda la parte de Mercado Pago.
                forma_mp = str(data.get('entidad_pago') or '').upper()
                if forma_mp != 'MERCADOPAGO_ALIAS':
                    return Response({
                        'status': 'error',
                        'error': 'La parte de Mercado Pago del pago mixto debe estar confirmada (QR aprobado o transferencia por alias).'
                    }, status=400)
                medio_pago = 'MERCADO_PAGO'
                entidad_pago = 'MIXTO'
                codigo_transaccion = f"{forma_mp}:{float(monto_mp):.2f}|EFECTIVO:{float(monto_efectivo):.2f}"

        # ---------------------------------------------------------
        # 8. CREAR TURNO CON SILLA ASIGNADA
        # ---------------------------------------------------------
        turno = Turno.objects.create(
            cliente=cliente,
            peluquero=peluquero,
            silla=silla_asignada,  # 🔥 ASIGNAMOS LA SILLA (puede ser None)
            fecha=fecha_obj,
            hora=hora_obj,
            canal=canal,
            tipo_pago=tipo_pago,
            medio_pago=medio_pago,
            monto_seña=monto_seña,
            monto_total=monto_final,
            monto_original=monto_total_original,
            descuento_aplicado=descuento_aplicado,
            duracion_total=duracion_total,
            estado='RESERVADO',
            codigo_transaccion=codigo_transaccion,
            entidad_pago=entidad_pago,
            mp_payment_id=mp_payment_id,
            nro_transaccion=None
        )
        turno.servicios.set(servicios)
        
        # ---------------------------------------------------------
        # 9. MARCAR CUPÓN COMO USADO
        # ---------------------------------------------------------
        if cupon_usado:
            try:
                cupon_usado.estado = 'USADA'
                cupon_usado.turno_canje = turno
                cupon_usado.fecha_uso = timezone.now()
                cupon_usado.save()
                print(f"✅ Cupón {cupon_usado.codigo} marcado como USADO")
            except Exception as e:
                print(f"⚠️ Error al marcar cupón como usado: {e}")
        
        # ---------------------------------------------------------
        # 10. MERCADO PAGO Y CAJA
        # ---------------------------------------------------------
        mp_data = None
        procesar_pago = False
        
        if canal == 'WEB' and medio_pago == 'MERCADO_PAGO' and not pago_uuid:
            print("💳 Iniciando Checkout MercadoPago...")
            try:
                from .mercadopago_service import MercadoPagoService
                mp_service = MercadoPagoService()
                
                pref_data = {
                    'turno_id': turno.id,
                    'monto_pago': float(monto_seña),
                    'cliente_nombre': f"{cliente.nombre} {cliente.apellido}",
                    'cliente_correo': cliente.correo or "cliente@hairsoft.com",
                    'peluquero_nombre': peluquero.nombre,
                    'es_pago_total': (tipo_pago == 'TOTAL')
                }
                
                res_mp = mp_service.crear_preferencia_seña(pref_data)
                
                if res_mp.get('success'):
                    procesar_pago = True
                    link = res_mp.get('init_point')
                    mp_data = {
                        'init_point': link,
                        'preference_id': res_mp.get('preference_id'),
                        'monto': float(monto_seña)
                    }
                    print(f"✅ Link MP generado: {link}")
                else:
                    print(f"❌ Error MP: {res_mp.get('error')}")
                    
            except Exception as e:
                print(f"💥 Error crítico MP: {e}")
                traceback.print_exc()
        
        # 🔦 PAGO WEB POR QR APROBADO (pago_uuid): el webhook TEMP_ no registra caja
        # (concepto_caja = None). Registramos aquí el INGRESO, idempotente por
        # descripción, para que el turno tenga base de INGRESOS para futuros reintegros
        # (disponible = INGRESOS - EGRESOS del turno).
        elif canal == 'WEB' and pago_uuid and mp_payment_id:
            sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
            descripcion_mov = f"Cobro QR Turno #{turno.id} (MP: {mp_payment_id})"
            if MovimientoCaja.objects.filter(descripcion=descripcion_mov).exists():
                print(f"⚠️ QR {mp_payment_id} ya registrado en caja. Ignorando duplicado.")
            else:
                MovimientoCaja.objects.create(
                    sesion_caja=sesion_abierta,
                    tipo='INGRESO',
                    metodo_pago='MERCADO_PAGO',
                    concepto='TURNO_WEB',
                    monto=monto_seña,
                    descripcion=descripcion_mov,
                    turno_relacionado=turno
                )
                estado_caja = f"en Caja #{sesion_abierta.id}" if sesion_abierta else "como HUÉRFANO (caja cerrada)"
                print(f"💰 INGRESO QR registrado ${monto_seña} {estado_caja} (Turno #{turno.id})")

        # 💵 SI ES PRESENCIAL (NO QR) Y SE PAGÓ ALGO, LO REGISTRAMOS EN LA CAJA
        elif canal == 'PRESENCIAL' and sesion_abierta and monto_seña > 0:
            if es_mixto:
                # Pago mixto: un movimiento de caja por cada medio (filosofía del POS)
                if monto_efectivo > 0:
                    MovimientoCaja.objects.create(
                        sesion_caja=sesion_abierta,
                        tipo='INGRESO',
                        metodo_pago='EFECTIVO',
                        concepto='TURNO_PRESENCIAL',
                        monto=monto_efectivo,
                        descripcion=f"Cobro Turno (Presencial) #{turno.id} - Cliente: {cliente.nombre} (pago mixto efectivo)",
                        turno_relacionado=turno
                    )
                if monto_mp > 0:
                    MovimientoCaja.objects.create(
                        sesion_caja=sesion_abierta,
                        tipo='INGRESO',
                        metodo_pago='MERCADO_PAGO',
                        concepto='TURNO_PRESENCIAL',
                        monto=monto_mp,
                        descripcion=f"Cobro Turno (Presencial) #{turno.id} - Cliente: {cliente.nombre} (pago mixto MP)",
                        turno_relacionado=turno
                    )
                print(f"✅ Ingreso a caja registrado por ${monto_efectivo} EFECTIVO + ${monto_mp} MERCADO_PAGO")
            else:
                metodo_pago_caja = 'EFECTIVO'
                if 'MERCADO' in str(medio_pago).upper():
                    metodo_pago_caja = 'MERCADO_PAGO'

                MovimientoCaja.objects.create(
                    sesion_caja=sesion_abierta,
                    tipo='INGRESO',
                    metodo_pago=metodo_pago_caja,
                    concepto='TURNO_PRESENCIAL',
                    monto=monto_seña,
                    descripcion=f"Cobro Turno (Presencial) #{turno.id} - Cliente: {cliente.nombre}",
                    turno_relacionado=turno
                )
                print(f"✅ Ingreso a caja registrado por ${monto_seña}")

        # ---------------------------------------------------------
        # 11. RESPUESTA FINAL
        # ---------------------------------------------------------
        print(f"✅ Turno creado exitosamente: ID {turno.id}")
        
        # 🔥 DISPARADOR DE NOTIFICACIÓN AGREGADO AQUÍ 🔥
        if canal == 'WEB':
            from usuarios.models import Notificacion
            Notificacion.objects.create(
                tipo='TURNO',
                mensaje=f'{cliente.nombre} {cliente.apellido} reservó turno web para el {fecha_str}.',
                link='/turnos'
            )
        
        return Response({
            'status': 'ok',
            'turno_id': turno.id,
            'message': 'Turno reservado con éxito.',
            'procesar_pago': procesar_pago,
            'mp_data': mp_data,
            'descuento': {
                'aplicado': bool(cupon_usado),
                'porcentaje': cupon_usado.descuento_porcentaje if cupon_usado else 0,
                'monto': float(descuento_aplicado),
                'monto_original': float(monto_total_original),
                'monto_final': float(monto_final),
                'cupon_codigo': cupon_usado.codigo if cupon_usado else None
            }
        }, status=201)
        
    except Exception as e:
        print(f"💥 ERROR FATAL en crear_turno: {str(e)}")
        traceback.print_exc()
        return Response({'status': 'error', 'message': str(e)}, status=500)
    
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def listado_turnos(request):
    if request.method != 'GET':
        return JsonResponse({'error': 'Método no permitido'}, status=405)

    try:
        try:
            sanear_turnos_vencidos()
        except:
            pass

        user_autenticado = request.user
        
        rol_nombre = getattr(user_autenticado.rol, 'nombre', '').upper().strip() if hasattr(user_autenticado, 'rol') and user_autenticado.rol else ''

        turnos = Turno.objects.all().select_related('cliente', 'peluquero').prefetch_related('servicios').order_by('fecha', 'hora')

        # =======================================================
        # 🛡️ EL FILTRO DE PRIVACIDAD BLINDADO (REGLA DE ORO)
        # =======================================================
        es_admin_o_recep = rol_nombre in ['ADMINISTRADOR', 'ADMIN', 'RECEPCIONISTA', 'REC', 'SUPERUSER']

        if not es_admin_o_recep:
            turnos = turnos.filter(peluquero=user_autenticado)
        else:
            peluquero_id_query = request.GET.get('peluquero_id')
            if peluquero_id_query:
                turnos = turnos.filter(peluquero__id=peluquero_id_query)

        # 3. MANTENEMOS EL RESTO DE FILTROS
        estado = request.GET.get('estado')
        canal = request.GET.get('canal')
        fecha_desde = request.GET.get('fecha_desde')
        fecha_hasta = request.GET.get('fecha_hasta')
        fecha_exacta = request.GET.get('fecha')
        
        busqueda = request.GET.get('q')
        if busqueda:
            turnos = turnos.filter(
                Q(cliente__nombre__icontains=busqueda) |
                Q(cliente__apellido__icontains=busqueda) |
                Q(peluquero__nombre__icontains=busqueda) |
                Q(peluquero__apellido__icontains=busqueda) |
                Q(codigo_transaccion__icontains=busqueda) |
                Q(mp_payment_id__icontains=busqueda)
            )

        if estado:
            estado_map = {'RESERVADO': 'RESERVADO', 'CONFIRMADO': 'CONFIRMADO', 'CANCELADO': 'CANCELADO', 'COMPLETADO': 'COMPLETADO', 'PENDIENTE': 'RESERVADO'}
            if ',' in estado:
                estados_lista = [estado_map.get(e.strip().upper(), e.strip().upper()) for e in estado.split(',')]
                turnos = turnos.filter(estado__in=estados_lista)
            else:
                estado_bd = estado_map.get(estado.upper(), estado.upper())
                turnos = turnos.filter(estado=estado_bd)

        if canal:
            turnos = turnos.filter(canal=canal.upper())

        if fecha_exacta:
            try:
                fecha_e = datetime.strptime(fecha_exacta, "%Y-%m-%d").date()
                turnos = turnos.filter(fecha=fecha_e)
            except ValueError: pass

        if fecha_desde:
            try:
                fecha_d = datetime.strptime(fecha_desde, "%Y-%m-%d").date()
                turnos = turnos.filter(fecha__gte=fecha_d)
            except ValueError: pass
            
        if fecha_hasta:
            try:
                fecha_h = datetime.strptime(fecha_hasta, "%Y-%m-%d").date()
                turnos = turnos.filter(fecha__lte=fecha_h)
            except ValueError: pass

        # 4. LÓGICA DE PERMISOS PARA BOTONES EN EL FRONT
        from .models import ConfiguracionSistema
        margen_horas = ConfiguracionSistema.get_solo().margen_horas_cancelacion
        data = []
        ahora = timezone.now()

        for t in turnos:
            servicios_list = []
            duracion_total = 0
            for servicio in t.servicios.all():
                servicios_list.append({
                    'id': servicio.id,
                    'nombre': servicio.nombre,
                    'precio': float(servicio.precio),
                    'duracion': servicio.duracion,
                    'categoria': servicio.categoria.id if servicio.categoria else None
                })
                duracion_total += servicio.duracion

            try:
                fecha_turno_naive = datetime.combine(t.fecha, t.hora)
                fecha_turno = timezone.make_aware(fecha_turno_naive)
                cumple_tiempo = timezone.now() < (fecha_turno - timedelta(hours=margen_horas))
                
                es_jefe = rol_nombre in ['ADMINISTRADOR', 'ADMIN', 'RECEPCIONISTA', 'REC']
                es_su_peluquero = (not es_jefe and t.peluquero == user_autenticado)
                estado_activo = t.estado in ['RESERVADO', 'CONFIRMADO']

                puede_cancelar = estado_activo and (es_jefe or es_su_peluquero or cumple_tiempo)
                puede_modificar = puede_cancelar
                puede_completar = (t.estado in ['RESERVADO', 'CONFIRMADO'] and (es_jefe or es_su_peluquero))

            except Exception:
                puede_modificar = es_admin_o_recep
                puede_cancelar = es_admin_o_recep
                puede_completar = False

            turno_data = {
                'id': t.id,
                'fecha': t.fecha.strftime("%Y-%m-%d"),
                'fecha_turno': t.fecha.strftime("%Y-%m-%d"),
                'hora': t.hora.strftime("%H:%M"),
                'hora_turno': t.hora.strftime("%H:%M"),
                'estado': t.estado,
                'peluquero_id': t.peluquero.id,
                'cliente_id': t.cliente.id,
                'canal': getattr(t, 'canal', 'PRESENCIAL'),
                'tipo_pago': getattr(t, 'tipo_pago', 'PENDIENTE'),
                'monto_seña': float(getattr(t, 'monto_seña', 0)),
                'monto_total': float(getattr(t, 'monto_total', 0)),
                'saldo_a_favor': float(t.obtener_saldo_a_favor()),
                'cliente_nombre': t.cliente.nombre,
                'cliente_apellido': t.cliente.apellido,
                'peluquero_nombre': t.peluquero.nombre,
                'peluquero_apellido': t.peluquero.apellido,
                'servicios': servicios_list,
                'duracion_total': duracion_total,
                'puede_modificar': puede_modificar,
                'puede_cancelar': puede_cancelar,
                'puede_completar': puede_completar,
                'oferta_activa': getattr(t, 'oferta_activa', False),
                'medio_pago': t.medio_pago or 'PENDIENTE',
                'reembolsado': getattr(t, 'reembolsado', False),
                'reembolso_estado': getattr(t, 'reembolso_estado', None),
                'motivo_cancelacion': getattr(t, 'motivo_cancelacion', None),
                'obs_cancelacion': getattr(t, 'obs_cancelacion', None),
                'fecha_expiracion_oferta': t.fecha_expiracion_oferta.isoformat() if getattr(t, 'fecha_expiracion_oferta', None) else None,
                'codigo_transaccion': getattr(t, 'codigo_transaccion', None),
                'entidad_pago': getattr(t, 'entidad_pago', None),
                'mp_payment_id': getattr(t, 'mp_payment_id', None),
                'nro_transaccion': getattr(t, 'nro_transaccion', None)
            }
            
            data.append(turno_data)

        return JsonResponse(data, safe=False)

    except Exception as e:
        print(f"Error crítico en listado_turnos: {str(e)}")
        import traceback
        traceback.print_exc()
        return JsonResponse({'error': str(e)}, status=500)
    
@csrf_exempt
def verificar_disponibilidad(request):
    """
    Verifica disponibilidad REAL considerando la duración de los servicios.
    Evita solapamientos (que se pisen los horarios).
    """
    if request.method != 'GET':
        return JsonResponse({'error': 'Método no permitido'}, status=405)

    try:
        peluquero_id = request.GET.get('peluquero_id')
        fecha = request.GET.get('fecha')
        hora = request.GET.get('hora')
        # Recibimos los servicios para saber cuánto va a durar el turno
        servicios_ids = request.GET.getlist('servicios_ids[]') 

        if not all([peluquero_id, fecha, hora]):
            return JsonResponse({'status': 'error', 'message': "Faltan datos"}, status=400)

        # 1. Calcular duración total del turno que quiere sacar el cliente
        duracion_total = 0
        if servicios_ids:
            servicios = Servicio.objects.filter(id__in=servicios_ids)
            duracion_total = sum(s.duracion for s in servicios)
        
        # Si no mandan servicios, asumimos 30 min por defecto para validar el hueco mínimo
        if duracion_total == 0:
            duracion_total = 30

        # 2. Definir Rango del Nuevo Turno (Inicio y Fin Estimado)
        fecha_obj = datetime.strptime(fecha, "%Y-%m-%d").date()
        hora_inicio = datetime.strptime(hora, "%H:%M").time()
        
        inicio_dt = datetime.combine(fecha_obj, hora_inicio)
        fin_dt = inicio_dt + timedelta(minutes=duracion_total)

        # 3. Traer todos los turnos activos de ese peluquero en ese día
        turnos_existentes = Turno.objects.filter(
            fecha=fecha_obj,
            peluquero_id=peluquero_id,
            estado__in=['RESERVADO', 'COMPLETADO']
        ).exclude(estado='CANCELADO').prefetch_related('servicios')

        disponible = True
        mensaje = "Disponible"

        for t in turnos_existentes:
            duracion_t = sum(s.duracion for s in t.servicios.all())
            if duracion_t == 0: duracion_t = 15
            
            t_inicio = datetime.combine(fecha_obj, t.hora)
            t_fin = t_inicio + timedelta(minutes=duracion_t)

            if inicio_dt < t_fin and fin_dt > t_inicio:
                disponible = False
                mensaje = f"Horario ocupado. Hay un turno de {t.hora.strftime('%H:%M')} a {t_fin.time().strftime('%H:%M')}"
                break

        return JsonResponse({
            'status': 'ok',
            'disponible': disponible,
            'mensaje': mensaje,
            'duracion_estimada': duracion_total
        })

    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)

@api_view(['GET'])
@permission_classes([AllowAny])
def obtener_horarios_disponibles(request):
    fecha_str = request.GET.get('fecha')
    peluquero_id = request.GET.get('peluquero_id')
    servicio_id = request.GET.get('servicio_id')

    if not all([fecha_str, peluquero_id]):
        return Response({'error': 'Falta fecha o peluquero'}, status=400)

    try:
        # 1. Definir fecha y hora actual
        fecha_solicitada = datetime.strptime(fecha_str, "%Y-%m-%d").date()
        ahora = timezone.now()
        
        # 2. Buscar turnos OCUPADOS de ESE día
        # Usamos filter estricto por fecha.
        turnos = Turno.objects.filter(
            fecha=fecha_solicitada, 
            peluquero_id=peluquero_id,
            estado__in=['RESERVADO', 'COMPLETADO']
        ).exclude(estado='CANCELADO')

        # 3. Crear lista de rangos ocupados (SOLO HORAS)
        # Esto evita cualquier confusión de fechas cruzadas
        rangos_ocupados = []
        for t in turnos:
            inicio = t.hora
            duracion = getattr(t, 'duracion_total', 0)
            if not duracion:
                duracion = sum(s.duracion for s in t.servicios.all()) or 30
            
            # Calculamos hora fin sumando minutos a un dummy date
            dummy_date = datetime(2000, 1, 1, inicio.hour, inicio.minute)
            fin = (dummy_date + timedelta(minutes=duracion)).time()
            rangos_ocupados.append((inicio, fin))

        # 4. Obtener horarios de atención para esta fecha
        dia_semana = fecha_solicitada.weekday()
        horarios = get_horarios_cache()
        horario_dia = next((h for h in horarios if h['dia_semana'] == dia_semana), None)

        if not horario_dia or not horario_dia['trabaja']:
            return Response({'horarios': []})

        duracion_slot = 30
        if servicio_id:
            try:
                s = Servicio.objects.get(pk=servicio_id)
                duracion_slot = s.duracion
            except: pass

        rangos = []
        if horario_dia['hora_apertura_manana'] and horario_dia['hora_cierre_manana']:
            rangos.append((horario_dia['hora_apertura_manana'], horario_dia['hora_cierre_manana']))
        if horario_dia['hora_apertura_tarde'] and horario_dia['hora_cierre_tarde']:
            rangos.append((horario_dia['hora_apertura_tarde'], horario_dia['hora_cierre_tarde']))

        # 5. Generar Slots
        horarios_disponibles = []
        delta = timedelta(minutes=duracion_slot)

        for apertura, cierre in rangos:
            iter_dt = datetime.combine(fecha_solicitada, apertura)
            limit_dt = datetime.combine(fecha_solicitada, cierre)

            while iter_dt + delta <= limit_dt:
                slot_inicio = iter_dt.time()
                slot_fin = (iter_dt + delta).time()

                es_valido = True

                # A. Validar pasado (si es hoy)
                if fecha_solicitada == ahora.date():
                    margen = (ahora + timedelta(minutes=15)).time()
                    if slot_inicio < margen:
                        es_valido = False

                # B. Validar colisión con turnos
                if es_valido:
                    for ocupado_inicio, ocupado_fin in rangos_ocupados:
                        if slot_inicio < ocupado_fin and slot_fin > ocupado_inicio:
                            es_valido = False
                            break

                if es_valido:
                    horarios_disponibles.append(slot_inicio.strftime("%H:%M"))

                iter_dt += delta

        return Response({'horarios': horarios_disponibles})

    except Exception as e:
        print(f"Error horarios: {e}")
        return Response({'error': str(e)}, status=500)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def obtener_turnos_con_reembolso_pendiente(request):
    """Obtiene todos los turnos con reembolso pendiente"""
    try:
        turnos = Turno.objects.filter(
            reembolso_estado='PENDIENTE',
            estado='CANCELADO'
        ).select_related('cliente', 'peluquero')
        
        data = []
        for t in turnos:
            data.append({
                'id': t.id,
                'fecha': t.fecha.strftime('%d/%m/%Y'),
                'hora': t.hora.strftime('%H:%M'),
                'cliente_nombre': f"{t.cliente.nombre} {t.cliente.apellido}" if t.cliente else "Sin cliente",
                'peluquero_nombre': f"{t.peluquero.nombre} {t.peluquero.apellido}",
                'monto_seña': float(t.monto_seña),
                'monto_total': float(t.monto_total),
                'medio_pago': t.medio_pago,
                'motivo_cancelacion': t.motivo_cancelacion or "Sin motivo",
                'fecha_cancelacion': t.fecha_modificacion.strftime('%d/%m/%Y %H:%M')
            })
        
        return Response(data)
        
    except Exception as e:
        return Response({'error': str(e)}, status=500)
    
@csrf_exempt
def obtener_turno_por_id(request, turno_id):
    try:
        turno = Turno.objects.select_related(
            'cliente', 'peluquero', 'silla'
        ).prefetch_related('servicios').get(pk=turno_id)
        
        serializer = TurnoSerializer(turno)
        return JsonResponse(serializer.data, status=200)
        
    except Turno.DoesNotExist:
        return JsonResponse({'error': 'Turno no encontrado'}, status=404)
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)
    
@csrf_exempt
@api_view(['POST'])
@permission_classes([AllowAny]) 
def cambiar_estado_turno(request, turno_id, nuevo_estado):
    """
    Vista que cambia el estado del turno.
    Si se completa con saldo pendiente, el frontend envía 'metodo_pago_saldo'
    para registrar el cobro extra en MovimientoCaja y saldar la deuda.
    """
    from django.utils import timezone
    from .models import MovimientoCaja, SesionCaja  # <-- Agregamos SesionCaja

    try:
        turno = get_object_or_404(Turno, id=turno_id)
        
        # 1. Identificar rol
        user_rol = "CLIENTE"
        if request.user.is_authenticated and request.user.rol:
            user_rol = request.user.rol.nombre.upper()
            
        es_jefe = user_rol in ['ADMINISTRADOR', 'RECEPCIONISTA', 'ADMIN']
        
        print(f"🔄 Cambio estado Turno #{turno.id}: {turno.estado} -> {nuevo_estado} (Operador: {user_rol})")

        if turno.estado == nuevo_estado:
             return Response({'status': 'ok', 'message': f'El turno ya estaba en estado {nuevo_estado}'})

        with transaction.atomic():
            # --- LÓGICA PARA COMPLETAR ---
            if nuevo_estado == 'COMPLETADO':
                # Validar permisos (Jefe pasa siempre)
                if not es_jefe:
                    if turno.estado not in ['RESERVADO', 'CONFIRMADO']:
                        return Response({'status': 'error', 'message': 'No tienes permisos.'}, status=400)

                # Arreglar números para evitar errores
                if turno.monto_total <= 0:
                    total_calc = sum(s.precio for s in turno.servicios.all())
                    turno.monto_total = total_calc

                # 🔥 NUEVO: Procesar cobro del saldo si el frontend lo envía
                metodo_pago_saldo = request.data.get('metodo_pago_saldo', None)
                monto_a_cobrar = turno.monto_total - (turno.monto_seña or 0)

                if monto_a_cobrar > 0 and metodo_pago_saldo:
                    # Buscamos la caja abierta
                    sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
                    if not sesion_abierta:
                        return Response({'status': 'error', 'message': 'Debe abrir una caja antes de cobrar el saldo.'}, status=400)

                    # Registrar el ingreso extra en caja
                    MovimientoCaja.objects.create(
                        sesion_caja=sesion_abierta,      # En qué caja entra la plata
                        turno_relacionado=turno,         # El nombre correcto del modelo
                        monto=monto_a_cobrar,
                        tipo='INGRESO',                  # El nombre correcto del modelo
                        concepto='TURNO_PRESENCIAL',
                        descripcion=f'Cobro del saldo pendiente al completar turno #{turno.id} ({turno.cliente.nombre})',
                        metodo_pago=metodo_pago_saldo
                    )
                    turno.monto_seña = turno.monto_total
                    turno.tipo_pago = 'TOTAL'
                else:
                    if turno.tipo_pago == 'SENA_50':
                        turno.tipo_pago = 'TOTAL'
                        turno.monto_seña = turno.monto_total

            turno.estado = nuevo_estado
            turno.save() 
        
        return Response({
            'status': 'ok',
            'message': f'Turno #{turno.id} actualizado a {nuevo_estado} con éxito.',
            'nuevo_total': str(turno.monto_total)
        })
        
    except Exception as e:
        print(f"💥 Error crítico cambiando estado: {str(e)}")
        import traceback
        traceback.print_exc()
        return Response({'status': 'error', 'message': f'Error interno: {str(e)}'}, status=500)
    
@csrf_exempt
def completar_turno(request, turno_id):
    if request.method != 'POST':
        return JsonResponse({'error': 'Método no permitido'}, status=405)

    try:
        turno = Turno.objects.get(pk=turno_id)        
        if turno.estado != 'CONFIRMADO':
            return JsonResponse({
                'status': 'error',
                'message': 'Solo se pueden completar turnos en estado CONFIRMADO'
            }, status=400)
        turno.estado = 'COMPLETADO'
        turno.save()
        return JsonResponse({
            'status': 'ok',
            'message': 'Turno marcado como completado'
        })

    except Turno.DoesNotExist:
        return JsonResponse({
            'status': 'error',
            'message': 'Turno no encontrado'
        }, status=404)
    except Exception as e:
        print("Error al completar turno:", e)
        return JsonResponse({
            'status': 'error',
            'message': str(e)
        }, status=400)

@api_view(['POST'])
@permission_classes([AllowAny])
def actualizar_pago_presencial(request, turno_id):
    # 🛑 CHEQUEO DE CAJA
    sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
    if not sesion_abierta:
        return Response({"error": "Debe abrir una caja antes de cobrar un turno."}, status=status.HTTP_400_BAD_REQUEST)

    try:
        turno = Turno.objects.get(id=turno_id)
        data = request.data

        metodo_pago_raw = str(data.get('medio_pago', 'EFECTIVO')).upper()
        nuevo_tipo = data.get('tipo_pago')

        # 🛡️ REGLA DE NEGOCIO FUNDAMENTAL: pago ya registrado = IRROMPIBLE.
        # Fuente única de verdad: métodos del modelo Turno.
        # Una vez cobrado, el medio principal y el mp_payment_id no pueden cambiarse,
        # pero SÍ se puede cobrar el saldo restante pendiente con otro medio
        # (flujo "Cobrar restante": EFECTIVO o MERCADO PAGO QR).
        tiene_pago_mp_aprobado = turno.tiene_pago_principal_irrompible()
        tiene_seña_registrada = turno.tiene_pago_registrado()
        monto_total = (turno.monto_total or Decimal('0'))
        saldo_previamente_cobrado = Decimal(str(turno.monto_seña or 0))
        monto_pendiente = max(monto_total - saldo_previamente_cobrado, Decimal('0'))

        # Un request "reemplaza" el pago si NO hay saldo pendiente (pago total completo)
        busca_reemplazar_pago = (monto_pendiente <= 0)

        if tiene_pago_mp_aprobado and str(turno.medio_pago or '').upper() == 'MERCADO_PAGO':
            # No se puede cambiar el medio de pago principal de un turno MP total
            if busca_reemplazar_pago and metodo_pago_raw not in ('MERCADO_PAGO', 'PENDIENTE'):
                return Response(
                    {"error": "El turno tiene un pago por Mercado Pago aprobado e irrompible. No se puede cambiar a otro medio de pago."},
                    status=status.HTTP_409_CONFLICT
                )
            # No se puede cambiar SEÑA <-> PAGO TOTAL en un pago MP aprobado
            if nuevo_tipo and nuevo_tipo != turno.tipo_pago:
                return Response(
                    {"error": "El turno tiene un pago por Mercado Pago aprobado e irrompible. No se puede cambiar el tipo de pago (SEÑA/PAGO TOTAL)."},
                    status=status.HTTP_409_CONFLICT
                )
            # Nunca sobre-escribir mp_payment_id: solo se bloquea si se envía explícitamente
            # un nro_transaccion distinto al registrado.
            nuevo_nro_transaccion = str(data.get('nro_transaccion', '')).strip()
            if nuevo_nro_transaccion and nuevo_nro_transaccion != str(turno.mp_payment_id).strip():
                return Response(
                    {"error": "El pago por Mercado Pago es irrompible. No se puede sobre-escribir el mp_payment_id."},
                    status=status.HTTP_409_CONFLICT
                )
            # El saldo restante SÍ puede cobrarse con otro medio (efectivo, MP, transferencia),
            # pero nunca se sobre-escribe el medio_pago principal ni mp_payment_id:
            # el cobro restante va a medio_pago_restante.

        elif tiene_seña_registrada and str(turno.medio_pago or '').upper() not in ('', 'PENDIENTE'):
            # Pago inicial registrado (ej: seña en EFECTIVO): no se puede reemplazar el cobro principal.
            if busca_reemplazar_pago and metodo_pago_raw not in (str(turno.medio_pago or '').upper(), 'PENDIENTE'):
                return Response(
                    {"error": f"El turno tiene un pago registrado e irrompible por {turno.medio_pago}. No se puede cambiar de medio de pago."},
                    status=status.HTTP_409_CONFLICT
                )
            if nuevo_tipo and nuevo_tipo != turno.tipo_pago:
                return Response(
                    {"error": "El turno tiene un pago registrado e irrompible. No se puede cambiar el tipo de pago (SEÑA/PAGO TOTAL)."},
                    status=status.HTTP_409_CONFLICT
                )
            # Si hay saldo pendiente, el cobro va a medio_pago_restante (flujo "Cobrar restante"),
            # que permite EFECTIVO o MERCADO PAGO QR indistintamente.

        # monto_a_cobrar refleja la nueva deuda (0 si ya está todo pagado)
        monto_a_cobrar = monto_pendiente

        if monto_a_cobrar > 0:
            if tiene_pago_mp_aprobado or tiene_seña_registrada or (turno.medio_pago and str(turno.medio_pago).upper() not in ('PENDIENTE', '')):
                # Pago principal ya existe (MP o seña registrada) -> este cobro es SOLO el saldo restante
                turno.medio_pago_restante = metodo_pago_raw
                turno.entidad_pago_restante = data.get('entidad_pago')
                turno.codigo_transaccion_restante = data.get('nro_transaccion')
            else:
                # Primer cobro principal: EFECTIVO u otro medio
                turno.medio_pago = metodo_pago_raw
                turno.entidad_pago = data.get('entidad_pago')
                turno.codigo_transaccion = data.get('nro_transaccion')
                # Solo el webhook/autogenerado puede setear mp_payment_id, no el cliente


        # Actualizamos los montos: la seña refleja el total cobrado (seña previa + este cobro restante)
        cobro_restante_este_request = monto_a_cobrar
        turno.monto_seña = (turno.monto_seña or Decimal('0')) + cobro_restante_este_request
        # Recalcular pendiente tras aplicar este cobro
        monto_pendiente_despues = max((turno.monto_total or Decimal('0')) - (turno.monto_seña or 0), Decimal('0'))
        if monto_pendiente_despues <= 0 or (monto_a_cobrar <= 0):
            turno.tipo_pago = 'TOTAL'
        elif turno.tipo_pago in ('PENDIENTE', '') and monto_pendiente_despues < (turno.monto_total or Decimal('0')):
            turno.tipo_pago = 'SENA_50'
        turno.save()

        # 💵 REGISTRAR MOVIMIENTO EN LA CAJA (solo el nuevo dinero: saldo restante)
        # Usamos concepto 'COBRO_RESTANTE' para diferenciar del movimiento de la seña principal,
        # evitando colisiones falsas en el chequeo de idempotencia.
        if monto_a_cobrar > 0:
            concepto_mov = 'COBRO_RESTANTE' if (tiene_pago_mp_aprobado or tiene_seña_registrada) else 'TURNO_PRESENCIAL'
            descripcion_mov = f"Cobro Turno #{turno.id} - Cliente: {turno.cliente.nombre} - Restante ${monto_a_cobrar}" if concepto_mov == 'COBRO_RESTANTE' else f"Cobro Turno #{turno.id} - Cliente: {turno.cliente.nombre}"
            existing_filter = MovimientoCaja.objects.filter(
                turno_relacionado=turno, tipo='INGRESO', concepto=concepto_mov, monto=monto_a_cobrar
            )
            if existing_filter.exists():
                print(f"⚠️ Ya existe movimiento de caja para Turno #{turno.id} ({concepto_mov}) por ${monto_a_cobrar}. No se duplica ingreso.")
            else:
                MovimientoCaja.objects.create(
                    sesion_caja=sesion_abierta,
                    tipo='INGRESO',
                    metodo_pago=metodo_pago_raw,
                    concepto=concepto_mov,
                    monto=monto_a_cobrar,
                    descripcion=descripcion_mov,
                    turno_relacionado=turno
                )

        return Response({'status': 'ok', 'saldo_cobrado': float(monto_a_cobrar)})
    except Exception as e: 
        return Response({'error': str(e)}, status=500)

@csrf_exempt
@api_view(['POST'])
@permission_classes([AllowAny])
def actualizar_pago_turno(request, turno_id):
    """
    Actualiza el tipo de pago y monto total de un turno. 
    NO CAMBIA EL ESTADO (sigue siendo RESERVADO).
    """
    # 🛑 CHEQUEO DE CAJA
    sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
    if not sesion_abierta:
        return JsonResponse({'status': 'error', 'message': 'Debe abrir una caja antes de cobrar un turno.'}, status=400)

    try:
        turno = get_object_or_404(Turno, id=turno_id)
        # Soportamos dict normal o raw JSON
        data = request.data if hasattr(request, 'data') and request.data else json.loads(request.body)
        
        tipo_pago = data.get('tipo_pago')
        monto_total = Decimal(str(data.get('monto_total', turno.monto_total)))
        metodo_pago_raw = data.get('medio_pago', 'EFECTIVO')
        
        if tipo_pago not in ['SENA_50', 'TOTAL']:
            return JsonResponse({'status': 'error', 'message': 'Tipo de pago no válido'}, status=400)
        
        # 🔥 MAGIA DEFINITIVA: Calculamos la deuda real matemáticamente
        monto_a_cobrar = monto_total - (turno.monto_seña or Decimal('0'))
        
        if monto_a_cobrar > 0:
            if turno.monto_seña and turno.monto_seña > 0:
                # Si ya había puesto plata (Seña), guardamos este pago nuevo como el restante
                turno.medio_pago_restante = metodo_pago_raw
                turno.entidad_pago_restante = data.get('entidad_pago')
                turno.codigo_transaccion_restante = data.get('nro_transaccion')
            else:
                # Si nunca pagó nada, es el primer pago principal
                turno.medio_pago = metodo_pago_raw
                turno.entidad_pago = data.get('entidad_pago')
                turno.codigo_transaccion = data.get('nro_transaccion')
                if 'MERCADO' in str(turno.medio_pago).upper(): 
                    turno.mp_payment_id = data.get('nro_transaccion', '')

        # Actualizamos la plata y liquidamos la deuda en el turno
        turno.tipo_pago = 'TOTAL'
        if monto_total > 0:
            turno.monto_total = monto_total
            
        # 🟢 ESTO ARREGLA LA PANTALLA: Igualamos la seña al total porque ya canceló la deuda
        turno.monto_seña = turno.monto_total
            
        turno.save()

        # 💵 REGISTRAR MOVIMIENTO EN LA CAJA (Solo por la guita nueva que entró)
        metodo_pago_caja = 'EFECTIVO'
        if 'MERCADO' in str(metodo_pago_raw).upper():
            metodo_pago_caja = 'MERCADO_PAGO'

        if monto_a_cobrar > 0:
            MovimientoCaja.objects.create(
                sesion_caja=sesion_abierta,
                tipo='INGRESO',
                metodo_pago=metodo_pago_caja,
                concepto='TURNO_PRESENCIAL',
                monto=monto_a_cobrar,
                descripcion=f"Cobro Turno #{turno.id} - Cliente: {turno.cliente.nombre}",
                turno_relacionado=turno
            )
        
        return JsonResponse({
            'status': 'ok',
            'message': f'Pago actualizado a {tipo_pago}',
            'turno_id': turno.id
        })
        
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)

@csrf_exempt
def modificar_turno(request, turno_id):
    """
    Modifica un turno existente.
    CORRECCIÓN: El administrador puentea las reglas estrictas de penalidad del TurnoService.
    """
    import json
    from datetime import datetime
    from rest_framework.authtoken.models import Token
    from django.core.exceptions import ValidationError as DjangoValidationError
    from rest_framework.exceptions import ValidationError as DRFValidationError
    from django.db import transaction 
    from .models import Turno, Usuario, Servicio
    from .turno_service import TurnoService

    if request.method != 'POST':
        return JsonResponse({'error': 'Método no permitido'}, status=405)
    
    try:
        # 1. Verificar Autenticación (Token)
        auth_header = request.META.get('HTTP_AUTHORIZATION', '')
        if not auth_header.startswith('Token '):
            return JsonResponse({'error': 'Token requerido'}, status=401)
        
        token_key = auth_header.split(' ')[1]
        try:
            token = Token.objects.get(key=token_key)
            user = token.user
        except Token.DoesNotExist:
            return JsonResponse({'error': 'Token inválido'}, status=401)
        
        data = json.loads(request.body)
        
        with transaction.atomic():
            turno = Turno.objects.get(pk=turno_id)

            # 🛡️ REGLA DE NEGOCIO: Un turno cuya FECHA sea anterior a la fecha
            # actual de Argentina NO puede modificarse, sin bypass por rol.
            # Se compara SOLO la fecha (no la hora), ya que en una peluquería los
            # horarios reales pueden atrasarse por la atención al cliente.
            import pytz as _pytz
            tz_arg = _pytz.timezone('America/Argentina/Buenos_Aires')
            hoy_arg = timezone.now().astimezone(tz_arg).date()
            if turno.fecha < hoy_arg:
                return JsonResponse(
                    {'error': 'No se puede modificar un turno cuya fecha ya pasó.'},
                    status=400
                )

            # 🔥 CORRECCIÓN BACKEND: Detectamos si el que modifica es el STAFF / ADMIN
            es_admin = user.is_staff or (user.rol and user.rol.nombre.upper() in ['ADMINISTRADOR', 'RECEPCIONISTA'])

            # 2. Validar Reglas de Negocio (Solo para clientes, los Admins son Dios)
            if not es_admin and hasattr(turno, 'puede_ser_modificado'):
                puede, tiene_penalidad, mensaje = turno.puede_ser_modificado() 
                if not puede:
                   return JsonResponse({'error': mensaje}, status=400)
            
            # 3. Procesar Datos Nuevos
            nueva_fecha = data.get('fecha', turno.fecha)
            nueva_hora = data.get('hora', turno.hora)
            nuevo_peluquero_id = data.get('peluquero_id', turno.peluquero_id)
            nuevos_servicios_ids = data.get('servicios_ids')
            nuevo_tipo_pago = data.get('tipo_pago', turno.tipo_pago)
            nuevo_medio_pago = data.get('medio_pago', turno.medio_pago)
            nueva_entidad_pago = data.get('entidad_pago', turno.entidad_pago)
            nuevo_codigo_transaccion = data.get('codigo_transaccion', turno.codigo_transaccion)
            
            if isinstance(nueva_fecha, str):
                nueva_fecha = datetime.strptime(nueva_fecha, "%Y-%m-%d").date()
            
            if isinstance(nueva_hora, str):
                if len(nueva_hora) > 5:
                    nueva_hora = datetime.strptime(nueva_hora, "%H:%M:%S").time()
                else:
                    nueva_hora = datetime.strptime(nueva_hora, "%H:%M").time()
            
            # 4. Verificar Disponibilidad del Peluquero 
            cambio_critico = (str(nueva_fecha) != str(turno.fecha) or 
                              str(nueva_hora) != str(turno.hora) or 
                              int(nuevo_peluquero_id) != int(turno.peluquero_id))

            if cambio_critico and hasattr(turno, 'verificar_disponibilidad'):
                disponible = turno.verificar_disponibilidad(
                    fecha=nueva_fecha,
                    hora=nueva_hora,
                    peluquero_id=nuevo_peluquero_id,
                    excluir_turno_id=turno_id
                )
                if not disponible:
                    return JsonResponse({'error': 'El peluquero no está disponible en ese horario'}, status=400)

            # 🔥 SI ES ADMIN: Modificamos directo para evitar que TurnoService lo cancele por llegar tarde
            if es_admin:
                turno.fecha = nueva_fecha
                turno.hora = nueva_hora
                turno.peluquero_id = nuevo_peluquero_id
                
                # Actualizamos los montos (que pueden subir si agregó servicios)
                turno.monto_total = data.get('monto_total', turno.monto_total)
                turno.duracion_total = data.get('duracion_total', turno.duracion_total)
                turno.silla_id = data.get('silla', turno.silla_id)
                
                # 🔒 Regla: pago registrado = IRROMPIBLE. No cambiar medio principal.
                # Fuente única de verdad: métodos del modelo Turno.
                # Cubre: MP aprobado (-> no sobre-escribir mp_payment_id ni cambiar a efectivo)
                #        seña registrada por efectivo (-> no cambiar a QR/MP)
                pago_mp_aprobado = turno.tiene_pago_principal_irrompible()
                tiene_pago_registrado = turno.tiene_pago_registrado()
                medio_actual = str(turno.medio_pago or '').upper()

                if pago_mp_aprobado and medio_actual == 'MERCADO_PAGO':
                    if str(nuevo_medio_pago or '').upper() not in ('', 'MERCADO_PAGO', 'PENDIENTE'):
                        return JsonResponse(
                            {'error': 'El turno tiene un pago por Mercado Pago aprobado e irrompible. No se puede cambiar el medio de pago.'},
                            status=409
                        )
                    # Irrompible: tampoco se puede convertir SEÑA <-> PAGO TOTAL ni sobre-escribir el mp_payment_id.
                    if nuevo_tipo_pago and nuevo_tipo_pago != turno.tipo_pago:
                        return JsonResponse(
                            {'error': 'El turno tiene un pago registrado e irrompible. No se puede cambiar el tipo de pago (SEÑA/PAGO TOTAL).'},
                            status=409
                        )
                    # conserva medio_pago / mp_payment_id / tipo_pago / monto_seña; solo permite ajustar montos/restante
                    turno.tipo_pago = turno.tipo_pago
                    turno.monto_seña = turno.monto_seña
                    turno.mp_payment_id = turno.mp_payment_id
                    turno.entidad_pago = nueva_entidad_pago or turno.entidad_pago
                    # solo se permite setear codigo_transaccion si no existía previo
                    if not turno.codigo_transaccion and nuevo_codigo_transaccion:
                        turno.codigo_transaccion = nuevo_codigo_transaccion
                elif tiene_pago_registrado and str(nuevo_medio_pago or '').upper() not in ('', 'PENDIENTE', medio_actual):
                    # Seña previa por medio distinto -> no cambiar el medio principal
                    return JsonResponse(
                        {'error': f'El turno ya tiene un pago registrado por {medio_actual}. No se puede cambiar a {str(nuevo_medio_pago or "").upper()}.'},
                        status=409
                    )
                # 🔒 Irrompible con pago registrado: tampoco cambiar tipo_pago (SEÑA <-> TOTAL)
                elif (pago_mp_aprobado or tiene_pago_registrado) and nuevo_tipo_pago and nuevo_tipo_pago != turno.tipo_pago:
                    return JsonResponse(
                        {'error': 'El turno tiene un pago registrado e irrompible. No se puede cambiar el tipo de pago.'},
                        status=409
                    )
                else:
                    # SIN pago previo: se permite modificar los datos de pago libremente
                    turno.tipo_pago = nuevo_tipo_pago
                    turno.medio_pago = nuevo_medio_pago
                    turno.entidad_pago = nueva_entidad_pago

                if nuevo_codigo_transaccion:
                    turno.codigo_transaccion = nuevo_codigo_transaccion
                    
                if nuevos_servicios_ids:
                    servicios_obj = Servicio.objects.filter(pk__in=nuevos_servicios_ids)
                    turno.servicios.set(servicios_obj)
                    
                turno.save()

                # 🔥 COBRO OPCIONAL DE LA DIFERENCIA (solo Administración):
                # El admin elige "Abonar ahora" (Efectivo / Mercado Pago QR / Mercado Pago Alias)
                # o "Abonar al finalizar" (queda como saldo pendiente del turno).
                from .models import MovimientoCaja, SesionCaja
                from usuarios.middleware import _thread_locals

                monto_total_ahora = Decimal(str(turno.monto_total or 0))
                # Lo "ya abonado" es lo realmente registrado en BD (monto_seña).
                # Los turnos TOTAL saldados ya tienen monto_seña = monto_total
                # (lo normalizan el webhook MP y el registro presencial), así que
                # si el total sube, la diferencia = total nuevo - lo efectivamente pagado.
                seña_base = Decimal(str(turno.monto_seña or 0))
                if seña_base > monto_total_ahora:
                    seña_base = monto_total_ahora
                    turno.monto_seña = monto_total_ahora

                cobrar_diferencia = data.get('cobrar_diferencia', 'finalizar')
                try:
                    monto_diferencia = Decimal(str(data.get('monto_diferencia') or 0))
                except (TypeError, ValueError, InvalidOperation):
                    monto_diferencia = Decimal('0')

                if cobrar_diferencia == 'ahora' and monto_diferencia > 0:
                    # El monto a cobrar no puede superar el saldo real pendiente del turno.
                    saldo_real = max(Decimal('0'), monto_total_ahora - seña_base)
                    if monto_diferencia > saldo_real + Decimal('0.01'):
                        transaction.set_rollback(True)
                        return JsonResponse({'error': 'El monto de la diferencia no puede superar el saldo pendiente del turno.'}, status=400)

                    metodo_dif = str(data.get('metodo_diferencia') or '').upper()
                    pago_uuid = data.get('pago_uuid')
                    sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()

                    if metodo_dif == 'MERCADO_PAGO' and pago_uuid:
                        # ✅ QR aprobado (pago detectado automáticamente): confirmación sin clic extra
                        from .models import PagoTemporal
                        pago_temp = PagoTemporal.objects.filter(uid=pago_uuid, pagado=True, usado=False).first()
                        if not pago_temp:
                            transaction.set_rollback(True)
                            return JsonResponse({'error': 'Pago por QR no encontrado o ya utilizado'}, status=400)
                        monto_aprobado = Decimal(str(pago_temp.monto or 0))
                        if monto_aprobado < monto_diferencia - Decimal('0.01'):
                            transaction.set_rollback(True)
                            return JsonResponse({'error': f'El monto del pago (${pago_temp.monto}) no cubre la diferencia a cobrar (${monto_diferencia}).'}, status=400)
                        monto_diferencia = min(monto_diferencia, monto_aprobado)
                        turno.monto_seña = (turno.monto_seña or 0) + monto_diferencia
                        turno.mp_payment_id_saldo = pago_temp.mp_payment_id or ''
                        if (turno.monto_seña or 0) >= (turno.monto_total or 0):
                            turno.tipo_pago = 'TOTAL'
                            turno.medio_pago_restante = 'MERCADO_PAGO'
                        pago_temp.usado = True
                        pago_temp.save()
                        descripcion_mov = f"Cobro diferencia QR Turno #{turno.id} (MP: {pago_temp.mp_payment_id})"
                        if not MovimientoCaja.objects.filter(descripcion=descripcion_mov).exists():
                            MovimientoCaja.objects.create(
                                sesion_caja=sesion_abierta,
                                tipo='INGRESO',
                                metodo_pago='MERCADO_PAGO',
                                concepto='COBRO_RESTANTE',
                                monto=monto_diferencia,
                                descripcion=descripcion_mov,
                                turno_relacionado=turno
                            )
                    elif metodo_dif == 'MERCADO_PAGO_ALIAS':
                        # ✅ Transferencia por alias confirmada manualmente por el cajero
                        turno.monto_seña = (turno.monto_seña or 0) + monto_diferencia
                        if (turno.monto_seña or 0) >= (turno.monto_total or 0):
                            turno.tipo_pago = 'TOTAL'
                            turno.medio_pago_restante = 'MERCADO_PAGO'
                        descripcion_mov = f"Cobro diferencia Alias Turno #{turno.id}"
                        MovimientoCaja.objects.create(
                            sesion_caja=sesion_abierta,
                            tipo='INGRESO',
                            metodo_pago='MERCADO_PAGO',
                            concepto='COBRO_RESTANTE',
                            monto=monto_diferencia,
                            descripcion=descripcion_mov,
                            turno_relacionado=turno
                        )
                    elif metodo_dif == 'EFECTIVO':
                        # ✅ Efectivo confirmado manualmente (requiere caja abierta)
                        if not sesion_abierta:
                            transaction.set_rollback(True)
                            return JsonResponse({'error': 'Debe abrir una caja antes de cobrar la diferencia.'}, status=400)
                        turno.monto_seña = (turno.monto_seña or 0) + monto_diferencia
                        if (turno.monto_seña or 0) >= (turno.monto_total or 0):
                            turno.tipo_pago = 'TOTAL'
                            turno.medio_pago_restante = 'EFECTIVO'
                        descripcion_mov = f"Cobro diferencia Turno #{turno.id} - Efectivo"
                        MovimientoCaja.objects.create(
                            sesion_caja=sesion_abierta,
                            tipo='INGRESO',
                            metodo_pago='EFECTIVO',
                            concepto='COBRO_RESTANTE',
                            monto=monto_diferencia,
                            descripcion=descripcion_mov,
                            turno_relacionado=turno
                        )

                turno.save()
                nuevo_turno = turno
                mensaje_service = "Turno actualizado exitosamente por Administración."
                mp_data = None

            else:
                # SI ES CLIENTE: Sigue pasando por las reglas de TurnoService
                nuevos_datos = {
                    'fecha': nueva_fecha,
                    'hora': nueva_hora,
                    'peluquero': Usuario.objects.get(pk=nuevo_peluquero_id),
                    'cliente': turno.cliente,
                    'servicios': Servicio.objects.filter(pk__in=nuevos_servicios_ids) if nuevos_servicios_ids is not None else turno.servicios.all(),
                    'canal': turno.canal, 
                    'tipo_pago': nuevo_tipo_pago,
                    'medio_pago': nuevo_medio_pago,
                    'entidad_pago': nueva_entidad_pago,
                    'codigo_transaccion': nuevo_codigo_transaccion,
                    'monto_total': data.get('monto_total', turno.monto_total),
                    'duracion_total': data.get('duracion_total', turno.duracion_total),
                    'cup_codigo': data.get('cup_codigo')
                }

                try:
                    exito, mensaje_service, nuevo_turno = TurnoService.modificar_turno(turno_id, nuevos_datos, user)
                    if not exito:
                        transaction.set_rollback(True) 
                        return JsonResponse({'error': mensaje_service}, status=400)
                except (DjangoValidationError, DRFValidationError) as ve:
                    transaction.set_rollback(True) 
                    error_msg = ve.detail.get('error') if hasattr(ve, 'detail') and isinstance(ve.detail, dict) else str(ve.message if hasattr(ve, 'message') else ve)
                    if isinstance(error_msg, list): error_msg = error_msg[0]
                    return JsonResponse({'error': error_msg}, status=400)

                # MERCADO PAGO SOLO PARA CLIENTES QUE MODIFICAN TARDE
                mp_data = None
                es_modificacion_tarde = "Fuera de término" in mensaje_service
                
                # 🔒 Bloqueo: si el turno YA tiene un pago aprobado registrado (mp_payment_id),
                # no se debe regenerar QR ni sobre-escribir el cobro existente.
                # (Fuente única de verdad: Turno.tiene_pago_principal_irrompible)
                pago_ya_registrado = nuevo_turno.tiene_pago_principal_irrompible()
                
                if es_modificacion_tarde and nuevo_turno.medio_pago == 'MERCADO_PAGO' and not pago_ya_registrado:
                    try:
                        from .mercadopago_service import MercadoPagoService
                        monto_total_float = float(nuevo_turno.monto_total or 0)
                        monto_a_cobrar = monto_total_float / 2 if nuevo_turno.tipo_pago == 'SENA_50' else monto_total_float
                        
                        if monto_a_cobrar > 0:
                            mp_service = MercadoPagoService()
                            datos_pago = {
                                "monto_seña": monto_a_cobrar, 
                                "turno_id": nuevo_turno.id,
                                "peluquero_nombre": nuevo_turno.peluquero.nombre if nuevo_turno.peluquero else "Servicio",
                                "cliente_nombre": user.nombre if getattr(user, 'nombre', None) else "Cliente"
                            }
                            result = mp_service.crear_preferencia_seña(datos_pago)
                            
                            if result.get("success") and result.get("init_point"):
                                mp_data = {'init_point': result["init_point"]}
                                nuevo_turno.mp_payment_id = result.get("preference_id", "")
                                nuevo_turno.save(update_fields=['mp_payment_id'])
                            else:
                                transaction.set_rollback(True) 
                                error_mp = result.get("error", "Error desconocido en MercadoPago")
                                return JsonResponse({'error': f"Falla en MP: {error_mp}"}, status=400)
                                
                    except Exception as mp_error:
                        transaction.set_rollback(True) 
                        return JsonResponse({'error': f"Error generando MercadoPago: {str(mp_error)}"}, status=400)

                elif not es_modificacion_tarde:
                    # ✅ MODIFICACIÓN DENTRO DEL PLAZO (cliente web):
                    # La seña/pago ya abonado se conserva en el nuevo turno (lo maneja TurnoService).
                    # Si el nuevo total sube, el cliente elige:
                    #   - 'pendiente' -> la diferencia queda como saldo pendiente (pagar en el local)
                    #   - 'mp_link'   -> link de pago Mercado Pago por la diferencia (webhook TURNO_SALDO_)
                    #   - QR aprobado (pago_uuid) -> la diferencia se paga con QR y ya fue detectada
                    pago_diferencia = data.get('pago_diferencia', 'pendiente')
                    total_nuevo = Decimal(str(nuevo_turno.monto_total or 0))
                    abonado = Decimal(str(nuevo_turno.monto_seña or 0))
                    # El importe ya abonado es el monto_seña transferido por TurnoService
                    # (en los turnos TOTAL saldados ya está normalizado al total pagado original).
                    # NO se recalcula contra el nuevo total: si el cliente agrega servicios,
                    # solo debe cobrarse la diferencia (total_nuevo - abonado).
                    diferencia = max(Decimal('0'), total_nuevo - abonado)
                    pago_uuid_cliente = data.get('pago_uuid')

                    if pago_uuid_cliente:
                        from .models import PagoTemporal, MovimientoCaja, SesionCaja
                        pago_temp = PagoTemporal.objects.filter(uid=pago_uuid_cliente, pagado=True, usado=False).first()
                        if not pago_temp:
                            transaction.set_rollback(True)
                            return JsonResponse({'error': 'Pago por QR no encontrado o ya utilizado'}, status=400)
                        monto_aprobado = Decimal(str(pago_temp.monto or 0))
                        if monto_aprobado < diferencia - Decimal('0.01'):
                            transaction.set_rollback(True)
                            return JsonResponse({'error': f'El monto del pago (${pago_temp.monto}) no cubre la diferencia a abonar (${diferencia}).'}, status=400)
                        nuevo_turno.monto_seña = (nuevo_turno.monto_seña or 0) + monto_aprobado
                        nuevo_turno.mp_payment_id_saldo = pago_temp.mp_payment_id or ''
                        if (nuevo_turno.monto_seña or 0) >= (nuevo_turno.monto_total or 0):
                            nuevo_turno.tipo_pago = 'TOTAL'
                            nuevo_turno.medio_pago_restante = 'MERCADO_PAGO'
                        nuevo_turno.save()
                        pago_temp.usado = True
                        pago_temp.save()
                        descripcion_mov = f"Cobro diferencia QR Turno #{nuevo_turno.id} (MP: {pago_temp.mp_payment_id})"
                        if not MovimientoCaja.objects.filter(descripcion=descripcion_mov).exists():
                            sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
                            MovimientoCaja.objects.create(
                                sesion_caja=sesion_abierta,
                                tipo='INGRESO',
                                metodo_pago='MERCADO_PAGO',
                                concepto='COBRO_RESTANTE',
                                monto=monto_aprobado,
                                descripcion=descripcion_mov,
                                turno_relacionado=nuevo_turno
                            )
                        mp_data = None
                    elif pago_diferencia == 'mp_link' and diferencia > 0:
                        from .mercadopago_service import MercadoPagoService
                        mp_service = MercadoPagoService()
                        result = mp_service.crear_preferencia_saldo(nuevo_turno, float(diferencia))
                        if result.get('success'):
                            mp_data = {'init_point': result['init_point']}
                        else:
                            transaction.set_rollback(True)
                            return JsonResponse({'error': f"Falla en MP: {result.get('error')}"}, status=400)
                    # 'pendiente' (o diferencia <= 0): no se cobra nada, queda como saldo pendiente.

            return JsonResponse({
                'status': 'ok',
                'message': mensaje_service,
                'turno_id': nuevo_turno.id,
                'nueva_fecha': str(nuevo_turno.fecha),
                'nueva_hora': str(nuevo_turno.hora),
                'nuevo_monto_total': float(nuevo_turno.monto_total or 0),
                'saldo_pendiente': float(nuevo_turno.calcular_saldo_pendiente()),
                'mp_data': mp_data
            })

    except Turno.DoesNotExist:
        return JsonResponse({'error': 'Turno no encontrado'}, status=404)
    except Usuario.DoesNotExist:
        return JsonResponse({'error': 'Peluquero no encontrado'}, status=400)
    except Exception as e:
        print(f"Error CRITICO modificando turno: {str(e)}")
        return JsonResponse({'error': f'Error interno: {str(e)}'}, status=500)
    
@api_view(['POST'])
@csrf_exempt
@permission_classes([AllowAny])
def registrar_interes_turno(request):
    print("\n🔥 DEBUG: Registrando interés MULTI-SERVICIO")
    try:
        data = request.data
        cliente_id = data.get('cliente_id')
        peluquero_id = data.get('peluquero_id')
        servicios_ids = data.get('servicios_ids') # Esperamos lista: [1, 2, 3]
        
        # Manejo flexible de fecha/hora
        fecha_str = data.get('fecha') or data.get('fecha_deseada')
        hora_str = data.get('hora') or data.get('hora_deseada')

        if not all([cliente_id, peluquero_id, servicios_ids, fecha_str, hora_str]):
            return Response({'error': 'Faltan datos'}, status=400)

        # Parseo
        cliente = Usuario.objects.get(pk=cliente_id)
        peluquero = Usuario.objects.get(pk=peluquero_id)
        fecha_obj = datetime.strptime(fecha_str, "%Y-%m-%d").date()
        hora_obj = datetime.strptime(str(hora_str)[:5], "%H:%M").time()

        # Si viene un solo ID, lo hacemos lista
        if not isinstance(servicios_ids, list):
            servicios_ids = [servicios_ids]

        created_count = 0
        
        # 🔄 LOOP: Guardamos un registro de interés POR CADA servicio seleccionado
        # Esto permite recuperarlos todos después al aceptar la oferta
        for serv_id in servicios_ids:
            servicio = Servicio.objects.get(pk=serv_id)
            _, created = InteresTurnoLiberado.objects.get_or_create(
                cliente=cliente,
                peluquero=peluquero,
                fecha_deseada=fecha_obj,
                hora_deseada=hora_obj,
                servicio=servicio, # Guardamos CADA servicio
                defaults={'estado_oferta': 'pendiente'}
            )
            if created: created_count += 1

        print(f"✅ Interés guardado para {len(servicios_ids)} servicios.")
        return Response({'success': True, 'message': 'Te avisaremos si se libera.'})

    except Exception as e:
        print(f"❌ Error registrar_interes: {e}")
        return Response({'error': str(e)}, status=500)
    
@csrf_exempt
def listar_intereses_cliente(request, cliente_id=None):
    """
    Listar intereses de un cliente (para ver en su perfil)
    """
    if request.method != 'GET':
        return JsonResponse({'error': 'Método no permitido'}, status=405)

    try:
        from .models import InteresTurnoLiberado
        
        # Si no se especifica cliente_id, usar el usuario autenticado
        if not cliente_id and request.user.is_authenticated:
            cliente_id = request.user.id
        
        if not cliente_id:
            return JsonResponse({'error': 'Se requiere cliente_id'}, status=400)

        intereses = InteresTurnoLiberado.objects.filter(
            cliente_id=cliente_id
        ).select_related('servicio', 'peluquero').order_by('-fecha_registro')

        data = []
        for interes in intereses:
            data.append({
                'id': interes.id,
                'servicio_nombre': interes.servicio.nombre,
                'peluquero_nombre': f"{interes.peluquero.nombre} {interes.peluquero.apellido}",
                'fecha_deseada': interes.fecha_deseada.isoformat(),
                'hora_deseada': interes.hora_deseada.strftime("%H:%M"),
                'fecha_registro': interes.fecha_registro.isoformat(),
                'notificado': (interes.estado_oferta == 'enviada'),
                'fecha_notificacion': interes.fecha_notificacion.isoformat() if interes.fecha_notificacion else None
            })

        return JsonResponse(data, safe=False)

    except Exception as e:
        import logging
        logger = logging.getLogger(__name__)
        logger.error(f"Error en listar_intereses_cliente: {str(e)}")
        return JsonResponse({'error': str(e)}, status=500)

@csrf_exempt
def registrar_pago_turno(request, turno_id):
    """Registra un pago (seña o total) y actualiza estado"""
    try:
        turno = get_object_or_404(Turno, id=turno_id)
        data = json.loads(request.body)
        
        tipo_pago = data.get('tipo_pago')
        monto = Decimal(data.get('monto', 0))
        
        if tipo_pago not in ['SENA_50', 'TOTAL']:
            return JsonResponse({
                'status': 'error',
                'message': 'Tipo de pago no válido'
            }, status=400)
        
        # Actualizar datos de pago
        turno.tipo_pago = tipo_pago
        turno.monto_seña = monto
        
        # Si es pago total, el monto seña es igual al total
        if tipo_pago == 'TOTAL':
            turno.monto_total = monto
        
        # Cambiar estado a CONFIRMADO automáticamente
        turno.estado = 'CONFIRMADO'
        turno.save()
        
        return JsonResponse({
            'status': 'ok',
            'message': f'Pago registrado: {tipo_pago} - ${monto}',
            'turno_id': turno.id,
            'estado': turno.estado
        })
        
    except Exception as e:
        return JsonResponse({
            'status': 'error',
            'message': str(e)
        }, status=500)
    
@csrf_exempt
def procesar_sena_turno(request, turno_id):
    """Procesar seña de un turno"""
    if request.method != 'POST':
        return JsonResponse({'error': 'Método no permitido'}, status=405)

    try:
        turno = Turno.objects.get(id=turno_id)
        
        if turno.estado != 'RESERVADO':
            return JsonResponse({
                'status': 'error',
                'message': 'Solo se puede señar turnos en estado RESERVADO'
            }, status=400)

        # Calcular monto de seña
        monto_sena = turno.monto_total * 0.5

        # Actualizar turno
        turno.tipo_pago = 'SENA_50'
        turno.monto_seña = monto_sena
        turno.estado = 'CONFIRMADO'
        turno.save()

        return JsonResponse({
            'status': 'ok',
            'message': f'Seña procesada exitosamente. Monto: ${monto_sena}',
            'monto_sena': float(monto_sena)
        })

    except Turno.DoesNotExist:
        return JsonResponse({
            'status': 'error',
            'message': 'Turno no encontrado'
        }, status=404)
    except Exception as e:
        print(f"Error procesando seña: {e}")
        return JsonResponse({
            'status': 'error',
            'message': f'Error interno: {str(e)}'
        }, status=500)

@csrf_exempt
def completar_pago_turno(request, turno_id):
    """Completar pago de un turno (pagar resto de seña)"""
    if request.method != 'POST':
        return JsonResponse({'error': 'Método no permitido'}, status=405)

    sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
    if not sesion_abierta:
        return JsonResponse({'error': 'Debe abrir una caja antes de cobrar un turno.'}, status=400)

    try:
        turno = Turno.objects.get(id=turno_id)
        
        if turno.estado != 'CONFIRMADO' or turno.tipo_pago != 'SENA_50':
            return JsonResponse({
                'status': 'error',
                'message': 'Solo se puede completar pago de turnos confirmados con seña'
            }, status=400)

        # Calcular cuánto está pagando ahora
        monto_restante = turno.monto_total - (turno.monto_seña or 0)

        # Cambiar a pago total
        turno.tipo_pago = 'TOTAL'
        turno.monto_seña = turno.monto_total
        turno.save()

        # 💵 REGISTRAR MOVIMIENTO
        if monto_restante > 0:
            MovimientoCaja.objects.create(
                sesion_caja=sesion_abierta,
                tipo='INGRESO',
                metodo_pago='EFECTIVO', # Por defecto si este endpoint no recibe método
                concepto='TURNO_PRESENCIAL',
                monto=monto_restante,
                descripcion=f"Cobro restante Turno #{turno.id} - Cliente: {turno.cliente.nombre}",
                turno_relacionado=turno
            )

        return JsonResponse({
            'status': 'ok',
            'message': f'Pago completado exitosamente. Monto total: ${turno.monto_total}',
            'monto_total': float(turno.monto_total)
        })

    except Turno.DoesNotExist:
        return JsonResponse({
            'status': 'error',
            'message': 'Turno no encontrado'
        }, status=404)
    except Exception as e:
        print(f"Error completando pago: {e}")
        return JsonResponse({
            'status': 'error',
            'message': f'Error interno: {str(e)}'
        }, status=500)
    
@csrf_exempt
@api_view(['POST'])
@permission_classes([AllowAny])
def generar_qr_temporal(request):
    try:
        monto = request.data.get('monto', 0.1)
        title = request.data.get('title', 'Pago en HairSoft')
        uid_obj = uuid.uuid4()
        uid_str = str(uid_obj)

        from .models import PagoTemporal
        PagoTemporal.objects.create(uid=uid_obj, monto=monto)

        from .mercadopago_service import MercadoPagoService
        mp_service = MercadoPagoService()
        res_mp = mp_service.crear_preferencia_temporal(monto, uid_str, title=title)

        print(f"[QR_TEMP] MP response: {res_mp}")
        if res_mp.get('success'):
            return JsonResponse({
                'status': 'ok',
                'uid': uid_str,
                'init_point': res_mp['init_point'],
                'preference_id': res_mp['preference_id'],
                'monto': monto
            })
        else:
            return JsonResponse({'status': 'error', 'error': res_mp.get('error')}, status=500)
    except Exception as e:
        print(f"[QR_TEMP] Exception: {e}")
        import traceback
        traceback.print_exc()
        return JsonResponse({'status': 'error', 'error': str(e)}, status=500)

@api_view(['GET'])
@permission_classes([AllowAny])
def check_pago_temporal(request, uid):
    try:
        from .models import PagoTemporal
        pago = PagoTemporal.objects.filter(uid=uid).first()
        if not pago:
            print(f"[CHECK_TEMP] No encontrado: {uid}")
            return JsonResponse({'status': 'error', 'error': 'No encontrado'}, status=404)
        print(f"[CHECK_TEMP] uid={uid} pagado={pago.pagado} mp_payment_id={pago.mp_payment_id}")
        if not pago.pagado:
            try:
                from .mercadopago_service import MercadoPagoService
                mp_service = MercadoPagoService()
                search = mp_service.sdk.payment().search(
                    filters={"external_reference": f"TEMP_{uid}"}
                )
                if search['status'] == 200:
                    results = search['response'].get('results', [])
                    for pay in results:
                        if pay.get('status') == 'approved':
                            pago.mp_payment_id = str(pay['id'])
                            pago.pagado = True
                            pago.save()
                            print(f"✅ [CHECK_TEMP] Pago temporal {uid} confirmado vía MP API (payment_id={pay['id']})")
                            break
            except Exception as e2:
                print(f"[CHECK_TEMP] Error consultando MP API: {e2}")
        return JsonResponse({
            'pagado': pago.pagado,
            'mp_payment_id': pago.mp_payment_id,
            'monto': float(pago.monto)
        })
    except Exception as e:
        print(f"[CHECK_TEMP] Exception: {e}")
        return JsonResponse({'status': 'error', 'error': str(e)}, status=500)

@csrf_exempt
@api_view(['POST'])
@permission_classes([AllowAny])
def pagar_saldo_turno(request, turno_id):
    """
    Paga el saldo pendiente de un turno (SENA_50).
    EFECTIVO -> registra inmediato.
    MERCADO_PAGO -> genera preferencia MP, retorna init_point.
    """
    try:
        turno = Turno.objects.get(id=turno_id)
    except Turno.DoesNotExist:
        return Response({'error': 'Turno no encontrado'}, status=404)

    if turno.tipo_pago != 'SENA_50' or turno.medio_pago_restante:
        return Response({'error': 'No hay saldo pendiente para este turno'}, status=400)

    sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
    if not sesion_abierta:
        return Response({'error': 'Debe abrir una caja antes de cobrar.'}, status=400)

    total = float(turno.monto_total or 0)
    pagado = float(turno.monto_seña or 0)
    saldo = round(max(0, total - pagado), 2)

    if saldo <= 0:
        return Response({'error': 'El turno ya está saldado.'}, status=400)

    metodo = request.data.get('metodo', '')

    if metodo == 'EFECTIVO':
        turno.medio_pago_restante = 'EFECTIVO'
        turno.tipo_pago = 'TOTAL'
        turno.monto_seña = turno.monto_total
        turno.save()

        MovimientoCaja.objects.create(
            sesion_caja=sesion_abierta,
            tipo='INGRESO',
            metodo_pago='EFECTIVO',
            concepto='COBRO_RESTANTE',
            monto=saldo,
            descripcion=f"Cobro restante Turno #{turno.id} - Efectivo",
            turno_relacionado=turno
        )

        return Response({'status': 'ok', 'metodo': 'EFECTIVO', 'saldo': saldo})

    elif metodo == 'MERCADO_PAGO':
        mp_service = MercadoPagoService()
        resultado = mp_service.crear_preferencia_saldo(turno, saldo)

        if not resultado['success']:
            return Response({'error': resultado.get('error', 'Error al crear pago en MP')}, status=500)

        return Response({
            'status': 'ok',
            'metodo': 'MERCADO_PAGO',
            'saldo': saldo,
            'init_point': resultado['init_point'],
            'preference_id': resultado['preference_id']
        })

    elif metodo == 'ALIAS':
        nro_comprobante = str(request.data.get('nro_comprobante', '') or '').strip()
        turno.medio_pago_restante = 'MERCADO_PAGO'
        turno.tipo_pago = 'TOTAL'
        turno.monto_seña = turno.monto_total
        if nro_comprobante:
            turno.codigo_transaccion_restante = nro_comprobante
        turno.save()

        MovimientoCaja.objects.create(
            sesion_caja=sesion_abierta,
            tipo='INGRESO',
            metodo_pago='MERCADO_PAGO',
            concepto='COBRO_RESTANTE',
            monto=saldo,
            descripcion=f"Cobro restante Turno #{turno.id} - Alias MP" + (f" (Comp: {nro_comprobante})" if nro_comprobante else ""),
            turno_relacionado=turno
        )

        return Response({'status': 'ok', 'metodo': 'ALIAS', 'saldo': saldo})

    else:
        return Response({'error': f'Método de pago no válido: {metodo}'}, status=400)

@csrf_exempt
def turnos_ocupados(request):
    fecha = request.GET.get("fecha")
    peluquero_id = request.GET.get("peluquero_id") or request.GET.get("peluquero")

    if not fecha or not peluquero_id:
        return JsonResponse({"error": "Faltan parámetros"}, status=400)

    try:
        fecha_obj = datetime.strptime(fecha, "%Y-%m-%d").date()
    except ValueError:
        return JsonResponse({"error": "Formato de fecha inválido"}, status=400)

    # Traemos turnos que realmente ocupan un slot
    turnos = Turno.objects.filter(
        fecha=fecha_obj,
        peluquero_id=peluquero_id,
        estado__in=['RESERVADO', 'CONFIRMADO', 'COMPLETADO']
    ).prefetch_related('servicios')

    rangos_ocupados = []

    for t in turnos:
        # Calcular duración
        duracion = sum(s.duracion for s in t.servicios.all())
        if duracion == 0: duracion = 30

        # Calcular Inicio y Fin
        inicio = datetime.combine(fecha_obj, t.hora)
        fin = inicio + timedelta(minutes=duracion)

        rangos_ocupados.append({
            "inicio": inicio.strftime("%H:%M"),
            "fin": fin.strftime("%H:%M"),
            "estado": t.estado,
            "id": t.id
        })

    return JsonResponse({
        "fecha": fecha,
        "peluquero": peluquero_id,
        "ocupados": rangos_ocupados 
    })

# ================================
# Listado  de  Categorías
# ================================
@api_view(['GET'])
@permission_classes([AllowAny])
def listado_categorias_servicios(request):
    try:
        categorias = CategoriaServicio.objects.all().order_by('nombre')
        data = [
            {
                'id': c.id, 
                'nombre': c.nombre, 
                'descripcion': c.descripcion, # ✅ COMA AGREGADA (faltaba acá)
                'activo': c.activo           # ✅ Campo activo incluido
            } 
            for c in categorias
        ]
        return Response(data)
    except Exception as e:
        return Response({'error': str(e)}, status=500)

@api_view(['GET'])
@permission_classes([AllowAny])
def listado_categorias_productos(request):
    """
    Versión funcional para productos (reemplaza la clase genérica para evitar líos)
    """
    try:
        categorias = CategoriaProducto.objects.all().order_by('nombre')
        data = [
            {
                'id': c.id, 
                'nombre': c.nombre, 
                'descripcion': c.descripcion,
                'activo': c.activo
            } 
            for c in categorias
        ]
        return Response(data)
    except Exception as e:
        return Response({'error': str(e)}, status=500)


# ================================
# Categorías CRUD
# ================================
# --- FUNCIÓN AUXILIAR PARA COMPARAR SIN ACENTOS ---
def normalizar_texto(texto):
    """Elimina acentos y pasa a minúsculas para comparar (ej: 'Coloración' -> 'coloracion')"""
    if not texto:
        return ""
    return ''.join(c for c in unicodedata.normalize('NFD', texto) 
                  if unicodedata.category(c) != 'Mn').lower().strip()

@csrf_exempt
def crear_categoria_servicio(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)
    try:
        data = json.loads(request.body)
        nombre = data.get('nombre', '').strip()
        descripcion = data.get('descripcion', '').strip()
        
        if not nombre:
            return JsonResponse({'status': 'error', 'message': 'El nombre es obligatorio'}, status=400)
            
        # 🔥 VALIDACIÓN INSENSIBLE A ACENTOS
        nombre_norm = normalizar_texto(nombre)
        # Traemos todos los nombres y chequeamos en Python
        categorias = CategoriaServicio.objects.all()
        for cat in categorias:
            if normalizar_texto(cat.nombre) == nombre_norm:
                return JsonResponse({'status': 'error', 'message': f'Ya existe la categoría "{cat.nombre}"'}, status=400)
            
        cat = CategoriaServicio.objects.create(nombre=nombre, descripcion=descripcion)
        return JsonResponse({'status': 'ok', 'id': cat.id})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
    
@csrf_exempt
def editar_categoria_servicio(request, pk):
    cat = get_object_or_404(CategoriaServicio, pk=pk)
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)
    try:
        data = json.loads(request.body)
        nombre = data.get('nombre', '').strip()
        descripcion = data.get('descripcion', '').strip()
        # 🛡️ CAPTURA DE ESTADO
        activo = data.get('activo')
        
        if nombre:
            nombre_norm = normalizar_texto(nombre)
            categorias = CategoriaServicio.objects.exclude(pk=pk)
            for c in categorias:
                if normalizar_texto(c.nombre) == nombre_norm:
                    return JsonResponse({'status': 'error', 'message': f'Ya existe otra categoría llamada "{c.nombre}"'}, status=400)
            cat.nombre = nombre
            
        if descripcion is not None:
            cat.descripcion = descripcion
            
        if activo is not None:
            cat.activo = activo # 🔌 Guardamos el estado real
            
        cat.save()
        return JsonResponse({'status': 'ok', 'id': cat.id})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
    
@csrf_exempt
def eliminar_categoria_servicio(request, pk):
    cat = get_object_or_404(CategoriaServicio, pk=pk)
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)
    try:
        cat.activo = False
        cat.save()
        return JsonResponse({'status': 'ok', 'message': 'Categoría desactivada exitosamente'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)

@csrf_exempt
def crear_categoria_producto(request):
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)
    try:
        data = json.loads(request.body)
        nombre = data.get('nombre', '').strip()
        descripcion = data.get('descripcion', '').strip()
        
        if not nombre:
            return JsonResponse({'status': 'error', 'message': 'El nombre es obligatorio'}, status=400)
            
        nombre_norm = normalizar_texto(nombre)
        categorias = CategoriaProducto.objects.all()
        for cat in categorias:
            if normalizar_texto(cat.nombre) == nombre_norm:
                return JsonResponse({'status': 'error', 'message': f'Ya existe la categoría "{cat.nombre}" (los acentos no cuentan)'}, status=400)
            
        cat = CategoriaProducto.objects.create(nombre=nombre, descripcion=descripcion)
        return JsonResponse({'status': 'ok', 'id': cat.id})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
    
@csrf_exempt
def editar_categoria_producto(request, pk):
    cat = get_object_or_404(CategoriaProducto, pk=pk)
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)
    try:
        data = json.loads(request.body)
        nombre = data.get('nombre', '').strip()
        descripcion = data.get('descripcion', '').strip()
        # 🛡️ CAPTURA DE ESTADO
        activo = data.get('activo')
        
        if nombre:
            nombre_norm = normalizar_texto(nombre)
            categorias = CategoriaProducto.objects.exclude(pk=pk)
            for c in categorias:
                if normalizar_texto(c.nombre) == nombre_norm:
                    return JsonResponse({'status': 'error', 'message': f'Ya existe otra categoría llamada "{c.nombre}"'}, status=400)
            cat.nombre = nombre
            
        if descripcion is not None:
            cat.descripcion = descripcion
            
        if activo is not None:
            cat.activo = activo # 🔌 Guardamos el estado real
            
        cat.save()
        return JsonResponse({'status': 'ok', 'id': cat.id})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)
    
@csrf_exempt
def eliminar_categoria_producto(request, pk):
    cat = get_object_or_404(CategoriaProducto, pk=pk)
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'Método no permitido'}, status=405)
    try:
        cat.activo = False
        cat.save()
        return JsonResponse({'status': 'ok', 'message': 'Categoría desactivada exitosamente'})
    except Exception as e:
        return JsonResponse({'status': 'error', 'message': str(e)}, status=500)

# ================================
# GESTIÓN DE ROLES (DRF)
# ================================

@api_view(['GET'])
@permission_classes([AllowAny])
def listado_roles(request):
    roles = Rol.objects.all().order_by('nombre')
    serializer = RolSerializer(roles, many=True)
    return Response(serializer.data)

@api_view(['POST'])
@permission_classes([AllowAny])
def crear_rol(request):
    serializer = RolSerializer(data=request.data)
    if serializer.is_valid():
        serializer.save()
        return Response({'status': 'ok', 'message': 'Rol creado'}, status=201)
    return Response(serializer.errors, status=400)

@api_view(['GET', 'PUT', 'PATCH'])
@permission_classes([AllowAny])
def editar_rol(request, pk):
    rol = get_object_or_404(Rol, pk=pk)

    if request.method == 'GET':
        ids_permisos = list(rol.permisos.values_list('id', flat=True))
        return Response({
            'id': rol.id,
            'nombre': rol.nombre,
            'descripcion': rol.descripcion or '',
            'activo': rol.activo, 
            'permisos': ids_permisos
        })

    try:
        data = request.data
        
        if 'nombre' in data:
            rol.nombre = data['nombre'].strip()
        if 'descripcion' in data:
            rol.descripcion = data['descripcion'].strip()
            
        if 'activo' in data:
            rol.activo = data['activo']

        if 'permisos_ids' in data:
             ids = data['permisos_ids']
             if isinstance(ids, list):
                permisos = Permiso.objects.filter(id__in=ids)
                rol.permisos.set(permisos)
        elif 'permisos' in data:
            ids = data['permisos']
            if isinstance(ids, list):
                permisos = Permiso.objects.filter(id__in=ids)
                rol.permisos.set(permisos)
            
        rol.save()
        return Response({'status': 'ok', 'message': 'Rol actualizado'})
        
    except Exception as e:
        return Response({'message': str(e)}, status=500)
    
@api_view(['POST']) 
@permission_classes([AllowAny])
def eliminar_rol(request, pk):
    rol = get_object_or_404(Rol, pk=pk)
    rol.delete()
    return Response({'status': 'ok', 'message': 'Rol eliminado'})

# ================================
# LISTADO DE PERMISOS (Con Grupo Inventado)
# ================================
@api_view(['GET'])
@permission_classes([AllowAny])
def listado_permisos(request):
    permisos = Permiso.objects.filter(activo=True).order_by('codigo')
    data = []
    
    for p in permisos:
        grupo_nombre = p.descripcion if p.descripcion else 'General'
        
        data.append({
            'id': p.id,
            'nombre': p.nombre,
            'codigo': p.codigo,
            'grupo': grupo_nombre, 
            'descripcion': p.descripcion or ''
        })
        
    return Response(data)

# ================================
# API Mercado Pago
# ================================
@csrf_exempt
def crear_preferencia_pago_seña(request):
    """Crea una preferencia de pago para la seña de un turno"""
    if request.method != 'POST':
        return JsonResponse({'error': 'Método no permitido'}, status=405)
    
    try:
        data = json.loads(request.body)
        turno_id = data.get('turno_id')
        monto_sena = data.get('monto_sena')
        cliente_nombre = data.get('cliente_nombre')
        peluquero_nombre = data.get('peluquero_nombre')
        
        print(f" Creando preferencia MP - Turno: {turno_id}, Monto: {monto_sena}")
        
        if not all([turno_id, monto_sena]):
            return JsonResponse({
                'success': False, 
                'error': 'Faltan datos requeridos: turno_id y monto_sena'
            })

        # 🔒 Bloqueo: no generar otro QR si el turno YA tiene un pago aprobado registrado.
        # Un mp_payment_id aprobado es irrompible: no se regenera ni reemplaza el cobro.
        # (Fuente única de verdad: Turno.tiene_pago_principal_irrompible)
        from .models import Turno
        turno_existente = Turno.objects.filter(id=turno_id).first()
        if turno_existente and turno_existente.tiene_pago_principal_irrompible():
            return JsonResponse({
                'success': False,
                'error': 'El turno ya tiene un pago por Mercado Pago aprobado e irrompible. No se puede generar otro QR.'
            }, status=409)
        if turno_existente and turno_existente.tiene_pago_registrado():
            # Si el mp_payment_id existe pero no era el medio principal, igual bloqueamos regeneración
            return JsonResponse({
                'success': False,
                'error': 'El turno ya tiene un pago registrado. No se puede generar otro QR.'
            }, status=409)

        mp_service = MercadoPagoService()
        
        # Unificamos los nombres para que el service los encuentre sí o sí
        turno_data = {
            'turno_id': turno_id,
            'monto_pago': monto_sena, 
            'cliente_nombre': cliente_nombre,
            'peluquero_nombre': peluquero_nombre
        }
        
        resultado = mp_service.crear_preferencia_seña(turno_data)
        
        if resultado['success']:
            return JsonResponse({
                'success': True,
                'init_point': resultado['init_point'],
                'preference_id': resultado['preference_id']
            })
        else:
            return JsonResponse({
                'success': False,
                'error': resultado['error']
            })  
            
    except Exception as e:
        print(f"Error en crear_preferencia_pago_seña: {e}")
        return JsonResponse({
            'success': False,
            'error': f'Error interno: {str(e)}'
        })
# ================================================================
# 💸 FUNCIONES DE MERCADO PAGO
# ================================================================
@csrf_exempt
def pago_exitoso(request):
    """
    PROCESA EL PAGO Y REDIRIGE AL CLIENTE A SU HISTORIAL EN EL FRONTEND
    """
    from django.conf import settings
    try:
        payment_id = request.GET.get('payment_id')
        external_reference = request.GET.get('external_reference', '')
        
        frontend_url = settings.FRONTEND_URL

        if "PEDIDO_" in external_reference:
            pedido_id = external_reference.split('_')[1]
            pedido = PedidoWeb.objects.get(id=pedido_id)
            
            if pedido.estado != 'PAGADO':
                pedido.estado = 'PAGADO'
                pedido.mp_payment_id = payment_id
                pedido.save()
            
            return redirect(f"{frontend_url}/client/mis-pedidos?pago_exitoso=true&pedido_id={pedido_id}")

        elif "TURNO_SALDO" in external_reference:
            turno_id = external_reference.split('_')[2]
            turno = Turno.objects.get(id=turno_id)
            
            if not turno.mp_payment_id_saldo:
                turno.medio_pago_restante = 'MERCADO_PAGO'
                turno.mp_payment_id_saldo = payment_id
                turno.tipo_pago = 'TOTAL'
                turno.monto_seña = turno.monto_total
                turno.save()
            
            return redirect(f"{frontend_url}/turnos/listado?pago_exitoso=true&turno_id={turno_id}")

        elif "TURNO_" in external_reference:
            turno_id = external_reference.split('_')[1]
            turno = Turno.objects.get(id=turno_id)
            
            if not turno.mp_payment_id:
                turno.mp_payment_id = payment_id
                turno.save()
            
            return redirect(f"{frontend_url}/cliente/historial?pago_exitoso=true&turno_id={turno_id}")

        return redirect(f"{frontend_url}/cliente/dashboard")

    except Exception as e:
        print(f"❌ Error pago_exitoso: {e}")
        return redirect("http://localhost:5173/cliente/dashboard?error_pago=true")

@csrf_exempt
def pago_error(request):
    return redirect("http://localhost:5173/web/productos?pago_error=true")

@csrf_exempt
def pago_pendiente(request):
    return redirect("http://localhost:5173/client/mis-pedidos?pago_pendiente=true")

def procesar_reembolso_si_corresponde(turno):
    """
    Solo determina el tipo de reembolso pendiente.
    Nunca marca automáticamente como COMPLETADO ni toca la caja directamente.
    """
    if turno.reembolso_estado == 'COMPLETADO':
        return False, "El dinero ya fue devuelto."
    
    puso_plata = (turno.monto_seña > 0 or turno.tipo_pago == 'TOTAL')
    if not puso_plata:
        turno.reembolso_estado = 'NO_APLICA'
        turno.save()
        return False, "El turno no tiene pagos registrados."
    
    puede_cancelar, hay_reembolso, msg_tiempo = turno.puede_ser_cancelado()
    
    if not hay_reembolso:
        turno.reembolso_estado = 'NO_APLICA'
        turno.save()
        return False, f"Fuera de término para reembolso: {msg_tiempo}"
    
    turno.reembolso_estado = 'PENDIENTE'
    turno.save()

    if turno.medio_pago in ['MERCADOPAGO', 'MERCADO_PAGO']:
        return True, "⚠️ Reembolso PENDIENTE via Mercado Pago (requiere enviar el dinero y confirmar manual)"
    else:
        return True, "💰 Reembolso PENDIENTE (Efectivo) - Entregar dinero físico al cliente y confirmar manual"

@api_view(['GET'])
@permission_classes([AllowAny])
def me_api_view(request):
    from .models import Usuario
    
    user_id = request.headers.get('User-Id')
    user_rol = request.headers.get('User-Rol')
    
    print(f"🔍 Headers recibidos - User-ID: {user_id}, User-Rol: {user_rol}")
    
    if user_id:
        try:
            user = Usuario.objects.get(id=int(user_id))
            print(f"✅ Usuario encontrado: {user.nombre} {user.apellido}")
            
            return Response({
                'nombre': user.nombre,
                'apellido': user.apellido,
                'rol': user_rol or (user.rol.nombre if user.rol else 'Usuario')
            })
        except Usuario.DoesNotExist:
            print("❌ Usuario no encontrado en BD")
    
    print("❌ No hay usuario autenticado")
    return Response({
        'nombre': 'Invitado',
        'apellido': '',
        'rol': 'Invitado'
    })

class ProveedorListCreateView(generics.ListCreateAPIView):
    # Esto mantiene tu regla de listar TODOS (activos e inactivos) para la trazabilidad
    queryset = Proveedor.objects.all()
    serializer_class = ProveedorSerializer

    # ✅ CORRECCIÓN: Sobreescribimos perform_create para forzar el estado ACTIVO
    def perform_create(self, serializer):
        """
        Asegura que el proveedor se cree siempre con el estado 'ACTIVO',
        ya que no tiene lógica que nazca inactivo.
        """
        # Guardamos el objeto, estableciendo explícitamente el campo 'estado'
        serializer.save(estado='ACTIVO')


class ProveedorRetrieveUpdateDestroyView(generics.RetrieveUpdateDestroyAPIView):
    queryset = Proveedor.objects.all()
    serializer_class = ProveedorSerializer
    
    # Esta lógica para el "borrado suave" (trazabilidad) está PERFECTA
    def perform_destroy(self, instance):
        """
        Cambia el estado a 'INACTIVO' en lugar de eliminar el registro 
        físicamente de la base de datos.
        """
        instance.estado = 'INACTIVO'
        instance.save()

@api_view(['GET'])
@permission_classes([AllowAny])
def obtener_usuario_por_id(request, user_id):
    """Obtiene un usuario específico por ID (Manual y Seguro)"""
    try:
        user = Usuario.objects.get(id=user_id)
        
        # Devolvemos el diccionario a mano para evitar errores de Serializer
        return Response({
            'id': user.id,
            'nombre': user.nombre,
            'apellido': user.apellido,
            'correo': user.correo,
            'dni': user.dni if user.dni else 'No registrado',           # <--- CLAVE
            'telefono': user.telefono if user.telefono else 'No registrado', # <--- CLAVE
            'rol': user.rol.nombre if user.rol else 'Sin rol'
        })
    except Usuario.DoesNotExist:
        return Response({'error': 'Usuario no encontrado'}, status=404)
    except Exception as e:
        print(f"Error obteniendo usuario: {e}")
        return Response({'error': str(e)}, status=500)
    
# =================================
# VENTAS
# =================================
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def registrar_venta(request):
    """
    Registra una venta, descuenta stock y valida datos.
    Genera un único log de auditoría detallado.
    """
    print("💰 Iniciando registro de venta (Función Personalizada)...")
    data = request.data
    
    # 🛑 1. CHEQUEO DE CAJA OBLIGATORIO
    sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
    if not sesion_abierta:
        return Response(
            {"error": "Debe abrir una caja antes de registrar una venta."}, 
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        with transaction.atomic(): # 🔐 Bloque atómico
            
            # 1. Validar datos básicos
            usuario_vendedor = request.user
            cliente_id = data.get('cliente') or data.get('cliente_id')
            medio_pago_id = data.get('medio_pago') 
            items = data.get('detalles', [])

            entidad_pago = data.get('entidad_pago')
            codigo_transaccion = data.get('codigo_transaccion')

            pago_mixto = bool(data.get('pago_mixto'))
            monto_mp = data.get('monto_mp')
            monto_efectivo = data.get('monto_efectivo')

            if not items:
                return Response({"error": "La venta debe tener al menos un detalle."}, status=400)
            if not medio_pago_id:
                return Response({"error": "El medio de pago es obligatorio."}, status=400)

            # 2. Obtener Método de Pago
            try:
                medio_pago = MetodoPago.objects.get(id=medio_pago_id, activo=True)
            except MetodoPago.DoesNotExist:
                return Response({"error": "Método de pago inválido o inactivo."}, status=400)

            # 3. Crear Cabecera de Venta 
            venta = Venta(
                cliente_id=cliente_id if cliente_id else None,
                usuario=usuario_vendedor,
                tipo='PRODUCTO',
                medio_pago=medio_pago,
                total=0,
                entidad_pago=entidad_pago,
                codigo_transaccion=codigo_transaccion
            )
            
            # 🔥 APAGAMOS EL ESPÍA (señal) PARA ESTA VENTA ESPECÍFICA 🔥
            venta._disable_audit = True 
            venta.save()

            total_acumulado = 0
            productos_vendidos = [] # Para el log de auditoría

            # 4. Procesar items
            for item in items:
                producto_id = item.get('producto')
                cantidad = int(item.get('cantidad', 1))

                if cantidad <= 0:
                    raise Exception(f"La cantidad debe ser mayor a 0.")

                try:
                    producto = Producto.objects.select_for_update().get(id=producto_id)
                except Producto.DoesNotExist:
                    raise Exception(f"El producto con ID {producto_id} no existe.")

                if producto.stock_actual < cantidad:
                    raise Exception(f"Stock insuficiente para '{producto.nombre}'. Disponibles: {producto.stock_actual}, Solicitados: {cantidad}")
                
                # 📉 Descontar Stock con UPDATE para no disparar señal
                stock_anterior = producto.stock_actual # 🔥 Rescatamos stock viejo
                nuevo_stock = producto.stock_actual - cantidad
                Producto.objects.filter(id=producto.id).update(stock_actual=nuevo_stock)

                # 🔥 AGREGADO: HISTORIAL DE STOCK POR VENTA 🔥
                from .models import HistorialStock
                HistorialStock.objects.create(
                    producto=producto,
                    cantidad_anterior=stock_anterior,
                    cantidad_nueva=nuevo_stock,
                    motivo=f"Venta registrada en mostrador (Ticket #{venta.id})",
                    usuario=usuario_vendedor,
                    tipo_ajuste='VENTA'
                )

                precio_unitario = producto.precio 
                subtotal = float(precio_unitario) * cantidad

                # 🔥 También apagamos el espía para el DetalleVenta
                detalle = DetalleVenta(
                    venta=venta,
                    producto=producto,
                    cantidad=cantidad,
                    precio_unitario=precio_unitario,
                    subtotal=subtotal
                )
                detalle._disable_audit = True
                detalle.save()

                total_acumulado += subtotal
                productos_vendidos.append(f"{cantidad}x {producto.nombre}")

            # 5. Procesar Envío (Motomandados) si viene en el payload
            costo_envio = data.get('costo_envio')
            tiene_envio = costo_envio is not None and float(costo_envio) > 0

            if tiene_envio:
                total_acumulado += float(costo_envio)
                from .models import Envio as EnvioModel
                EnvioModel.objects.create(
                    venta=venta,
                    direccion_entrega=data.get('direccion_entrega', ''),
                    latitud_destino=float(data.get('latitud_destino', 0)),
                    longitud_destino=float(data.get('longitud_destino', 0)),
                    distancia_km=float(data.get('distancia_km', 0)),
                    costo_envio=float(costo_envio),
                    estado='PENDIENTE'
                )

            # 6. Guardar Total Final con UPDATE para no disparar señal
            Venta.objects.filter(id=venta.id).update(total=total_acumulado)

            # 💵 2. REGISTRAR EL MOVIMIENTO DE CAJA (soporta pago mixto MP + Efectivo)
            tipo_mp = str(medio_pago.tipo).upper()
            nombre_mp = str(medio_pago.nombre).upper()

            # Montos del desglose (solo relevantes en pago mixto) para el log de auditoría
            monto_mp_f = 0.0
            monto_efectivo_f = 0.0

            if pago_mixto:
                try:
                    monto_mp_f = float(monto_mp or 0)
                    monto_efectivo_f = float(monto_efectivo or 0)
                except (TypeError, ValueError):
                    raise Exception("Monto de pago mixto inválido.")

                if monto_mp_f <= 0 or monto_efectivo_f <= 0:
                    raise Exception("Los montos del pago mixto deben ser mayores a 0.")
                if abs((monto_mp_f + monto_efectivo_f) - total_acumulado) > 0.01:
                    raise Exception("Los montos del pago mixto no cubren exactamente el total de la venta.")

                forma_mp = str(entidad_pago or 'MERCADOPAGO_QR').upper()

                MovimientoCaja.objects.create(
                    sesion_caja=sesion_abierta,
                    tipo='INGRESO',
                    metodo_pago='MERCADO_PAGO',
                    concepto='VENTA',
                    monto=monto_mp_f,
                    descripcion=f"Venta #{venta.id} (pago mixto MP) - Cliente: {venta.cliente.nombre if venta.cliente else 'Consumidor Final'}",
                    venta_relacionada=venta
                )
                MovimientoCaja.objects.create(
                    sesion_caja=sesion_abierta,
                    tipo='INGRESO',
                    metodo_pago='EFECTIVO',
                    concepto='VENTA',
                    monto=monto_efectivo_f,
                    descripcion=f"Venta #{venta.id} (pago mixto efectivo) - Cliente: {venta.cliente.nombre if venta.cliente else 'Consumidor Final'}",
                    venta_relacionada=venta
                )

                Venta.objects.filter(id=venta.id).update(
                    entidad_pago='MIXTO',
                    codigo_transaccion=f"{forma_mp}:{monto_mp_f:.2f}|EFECTIVO:{monto_efectivo_f:.2f}"
                )
            else:
                if tipo_mp == 'MERCADO_PAGO' or 'MERCADO' in nombre_mp:
                    metodo_pago_caja = 'MERCADO_PAGO'
                else:
                    metodo_pago_caja = 'EFECTIVO'

                MovimientoCaja.objects.create(
                    sesion_caja=sesion_abierta,
                    tipo='INGRESO',
                    metodo_pago=metodo_pago_caja,
                    concepto='VENTA',
                    monto=total_acumulado,
                    descripcion=f"Venta #{venta.id} - Cliente: {venta.cliente.nombre if venta.cliente else 'Consumidor Final'}",
                    venta_relacionada=venta
                )

            from .auditoria_service import AuditoriaService

            detalles_venta = {
                'total_venta': f"${total_acumulado}",
                'metodo_pago': medio_pago.nombre,
                'productos_vendidos': " | ".join(productos_vendidos),
            }
            if pago_mixto:
                detalles_venta['tipo_pago'] = 'Pago Mixto (Mercado Pago + Efectivo)'
                detalles_venta['monto_mercado_pago'] = f"${monto_mp_f:.2f}"
                detalles_venta['monto_efectivo'] = f"${monto_efectivo_f:.2f}"

            # Registro maestro de la venta. La venta se creó con 'venta._disable_audit'
            # para no generar un CREAR duplicado; los MovimientoCaja asociados se
            # auditan vía signal y quedan agrupados por el mismo id_operacion.
            AuditoriaService.registrar(
                accion='CREAR',
                modelo_afectado='Venta',
                objeto_id=venta.id,
                detalles=detalles_venta,
                usuario=usuario_vendedor,
                contexto={
                    'operacion': 'registrar_venta',
                    'total': float(total_acumulado),
                    'metodo_pago': medio_pago.nombre,
                    'pago_mixto': pago_mixto,
                },
            )

            print(f"✅ Venta #{venta.id} registrada con éxito. Total: ${total_acumulado} {'(Incluye envío)' if tiene_envio else ''}")
            
            response_data = {
                "success": True,
                "message": "Venta registrada correctamente",
                "id": venta.id,
                "total": float(total_acumulado)
            }
            if tiene_envio:
                response_data["envio_creado"] = True

            return Response(response_data, status=status.HTTP_201_CREATED)

    except Exception as e:
        print(f"❌ Error al registrar venta: {str(e)}")
        return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
    
class VentaViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticatedOrReadOnly]
    
    queryset = Venta.objects.all()\
        .select_related('cliente', 'usuario', 'medio_pago')\
        .prefetch_related('detalles__producto', 'detalles__servicio')\
        .order_by('-fecha')
        
    serializer_class = VentaSerializer

    def list(self, request, *args, **kwargs):
        print("🔍 VentaViewSet.list - INICIO")
        
        # Debug: ver qué hay en la base de datos
        ventas_db = Venta.objects.all()
        print(f"📊 Ventas en BD: {ventas_db.count()}")
        for v in ventas_db:
            print(f"  - Venta {v.id}: {v.fecha} - ${v.total} - {v.tipo}")
        
        queryset = self.filter_queryset(self.get_queryset())
        print(f"🔍 QuerySet después de filtros: {queryset.count()}")
        
        try:
            serializer = self.get_serializer(queryset, many=True)
            print(f"✅ Serialización exitosa - {len(serializer.data)} ventas")
            print(f"📦 Datos serializados: {serializer.data}")
            return Response(serializer.data)
        except Exception as e:
            print(f"❌ ERROR en serialización: {str(e)}")
            import traceback
            print(f"🔍 Traceback: {traceback.format_exc()}")
            return Response({"error": f"Error en serialización: {str(e)}"}, status=500)

@csrf_exempt
def obtener_venta_para_edicion(request, venta_id):
    """Obtiene una venta específica con todos los datos para edición"""
    if request.method != 'GET':
        return JsonResponse({'error': 'Método no permitido'}, status=405)
    
    try:
        venta = Venta.objects\
            .select_related('cliente', 'usuario', 'medio_pago')\
            .prefetch_related('detalles__producto', 'detalles__servicio')\
            .get(id=venta_id)
        
        # Serializar la venta
        serializer = VentaSerializer(venta)
        venta_data = serializer.data
        
        # ✅ CORRECCIÓN: Cargar TODOS los productos (no solo disponibles)
        productos_todos = Producto.objects.all()
        venta_data['productos_disponibles'] = ProductoSerializer(
            productos_todos, 
            many=True
        ).data
        
        # ✅ CORRECCIÓN: Cargar métodos de pago
        metodos_pago = MetodoPago.objects.filter(activo=True)
        venta_data['metodos_pago'] = MetodoPagoSerializer(
            metodos_pago, 
            many=True
        ).data
        
        # ✅ CORRECCIÓN: Cargar categorías
        categorias = CategoriaProducto.objects.all()
        venta_data['categorias'] = CategoriaProductoSerializer(
            categorias,
            many=True
        ).data
        
        print(f"✅ Datos cargados - Productos: {len(productos_todos)}, Métodos pago: {len(metodos_pago)}, Categorías: {len(categorias)}")
        
        return JsonResponse(venta_data)
        
    except Venta.DoesNotExist:
        return JsonResponse({'error': 'Venta no encontrada'}, status=404)
    except Exception as e:
        print(f"Error al obtener venta: {str(e)}")
        return JsonResponse({'error': f'Error interno: {str(e)}'}, status=500)
    
@csrf_exempt
def actualizar_venta(request, venta_id):
    """Actualiza una venta existente con manejo correcto de stock y trazabilidad"""
    if request.method not in ['PUT', 'PATCH']:
        return JsonResponse({'error': 'Método no permitido'}, status=405)
    
    try:
        venta = Venta.objects.get(id=venta_id)
        
        if venta.anulada:
            return JsonResponse({'error': 'No se puede modificar una venta anulada'}, status=400)

        data = json.loads(request.body)
        
        print(f"🔄 Actualizando venta {venta_id} con datos:", data)
        
        with transaction.atomic():
            # 1. RESTAURAR STOCK de todos los productos de la venta anterior
            detalles_anteriores = venta.detalles.all()
            for detalle in detalles_anteriores:
                if detalle.producto:
                    # Usamos select_for_update para bloquear el registro
                    producto = Producto.objects.select_for_update().get(pk=detalle.producto.id)
                    producto.stock_actual += detalle.cantidad
                    producto.save()
                    print(f"✅ Stock restaurado: {producto.nombre} +{detalle.cantidad}")
            
            # 2. ELIMINAR detalles antiguos
            detalles_anteriores.delete()
            print("🗑️ Detalles antiguos eliminados")
            
            # 3. VALIDAR STOCK para los nuevos productos
            detalles_data = data.get('detalles', [])
            for detalle_data in detalles_data:
                producto_id = detalle_data.get('producto')
                cantidad = detalle_data.get('cantidad', 0)
                
                if producto_id and cantidad > 0:
                    producto = Producto.objects.select_for_update().get(id=producto_id)
                    if producto.stock_actual < cantidad:
                        return JsonResponse({
                            'error': f'Stock insuficiente para {producto.nombre}. Disponible: {producto.stock_actual}, Solicitado: {cantidad}'
                        }, status=400)
            
            # 4. CREAR NUEVOS DETALLES y actualizar stock
            total_venta = 0
            nuevos_detalles = []
            
            for detalle_data in detalles_data:
                producto_id = detalle_data.get('producto')
                cantidad = int(detalle_data.get('cantidad', 0))
                precio_unitario = float(detalle_data.get('precio_unitario', 0))
                subtotal = cantidad * precio_unitario
                total_venta += subtotal
                
                if producto_id and cantidad > 0:
                    producto = Producto.objects.select_for_update().get(id=producto_id)
                    # ACTUALIZAR STOCK - RESTAR la cantidad
                    producto.stock_actual -= cantidad
                    producto.save()
                    print(f"📦 Stock actualizado: {producto.nombre} -{cantidad}")
                
                # Crear detalle (Nota: Ajustar campos según tu modelo DetalleVenta)
                detalle = DetalleVenta(
                    venta=venta,
                    producto_id=producto_id,
                    cantidad=cantidad,
                    precio_unitario=precio_unitario,
                    subtotal=subtotal
                )
                nuevos_detalles.append(detalle)
            
            # Guardar todos los detalles nuevos
            DetalleVenta.objects.bulk_create(nuevos_detalles)
            
            # 5. ACTUALIZAR VENTA (Total, Medio Pago y TRAZABILIDAD)
            venta.total = total_venta
            venta.medio_pago_id = data.get('medio_pago')
            
            # 🔥 GUARDAR CAMBIOS DE TRAZABILIDAD 🔥
            pago_mixto_edit = bool(data.get('pago_mixto'))
            monto_mp_edit = data.get('monto_mp')
            monto_efectivo_edit = data.get('monto_efectivo')

            if pago_mixto_edit:
                try:
                    monto_mp_f = float(monto_mp_edit or 0)
                    monto_efectivo_f = float(monto_efectivo_edit or 0)
                except (TypeError, ValueError):
                    return JsonResponse({'error': 'Monto de pago mixto inválido.'}, status=400)

                if monto_mp_f <= 0 or monto_efectivo_f <= 0:
                    return JsonResponse({'error': 'Los montos del pago mixto deben ser mayores a 0.'}, status=400)
                if abs((monto_mp_f + monto_efectivo_f) - total_venta) > 0.01:
                    return JsonResponse({'error': 'Los montos del pago mixto no cubren exactamente el total de la venta.'}, status=400)

                forma_mp = str(data.get('entidad_pago') or 'MERCADOPAGO_QR').upper()
                venta.entidad_pago = 'MIXTO'
                venta.codigo_transaccion = f"{forma_mp}:{monto_mp_f:.2f}|EFECTIVO:{monto_efectivo_f:.2f}"
            else:
                if 'entidad_pago' in data:
                    venta.entidad_pago = data.get('entidad_pago')
                if 'codigo_transaccion' in data:
                    venta.codigo_transaccion = data.get('codigo_transaccion')

            # Si hay un motivo de modificación, se podría guardar en un log o campo de observaciones
            # if 'motivo_modificacion' in data: ...

            venta.save()
            
            print(f"✅ Venta {venta_id} actualizada exitosamente. Total: ${total_venta}")
            print(f"💰 Medio: {venta.medio_pago}, Banco: {venta.entidad_pago}, Cód: {venta.codigo_transaccion}")
        
        return JsonResponse({
            'status': 'ok',
            'message': '✅ Venta actualizada correctamente',
            'venta_id': venta.id,
            'total': float(venta.total)
        })
            
    except Venta.DoesNotExist:
        return JsonResponse({'error': 'Venta no encontrada'}, status=404)
    except Producto.DoesNotExist as e:
        return JsonResponse({'error': f'Producto no encontrado: {str(e)}'}, status=400)
    except json.JSONDecodeError:
        return JsonResponse({'error': 'JSON inválido'}, status=400)
    except Exception as e:
        print(f"❌ Error al actualizar venta: {str(e)}")
        import traceback
        print(f"🔍 Traceback: {traceback.format_exc()}")
        return JsonResponse({'error': f'Error interno: {str(e)}'}, status=500)

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def _parsear_desglose_mixto(venta):
    """Devuelve (monto_mp, monto_efectivo) si la venta es mixta parseable, sino None."""
    if str(venta.entidad_pago or '').upper() != 'MIXTO':
        return None
    if not venta.codigo_transaccion:
        return None
    monto_mp = None
    monto_efectivo = None
    try:
        for parte in str(venta.codigo_transaccion).split('|'):
            if ':' not in parte:
                continue
            clave, valor = parte.rsplit(':', 1)
            monto = Decimal(str(valor).strip())
            if clave.strip().upper() == 'EFECTIVO':
                monto_efectivo = monto
            else:
                monto_mp = monto
    except Exception:
        return None
    if monto_mp is None or monto_efectivo is None or monto_mp <= 0 or monto_efectivo <= 0:
        return None
    return monto_mp, monto_efectivo


def anular_venta(request, venta_id):
    motivo = request.data.get('motivo')
    if not motivo or len(motivo.strip()) < 5:
        return Response({'error': 'Debe ingresar un motivo válido (mínimo 5 caracteres).'}, status=status.HTTP_400_BAD_REQUEST)

    # 🛑 CHEQUEO DE CAJA OBLIGATORIO PARA DEVOLVER PLATA
    sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
    if not sesion_abierta:
        return Response(
            {"error": "Debe abrir una caja antes de anular una venta y devolver el dinero."}, 
            status=status.HTTP_400_BAD_REQUEST
        )

    try:
        with transaction.atomic():
            venta = Venta.objects.select_for_update().get(id=venta_id)
            if venta.anulada:
                return Response({'error': 'Esta venta ya se encuentra anulada.'}, status=status.HTTP_400_BAD_REQUEST)

            productos_devueltos = []
            
            # 1. Devolver el stock usando UPDATE (no dispara auditoría automática)
            from .models import HistorialStock
            for detalle in venta.detalles.all():
                if detalle.producto:
                    producto = Producto.objects.select_for_update().get(id=detalle.producto.id)
                    nuevo_stock = producto.stock_actual + detalle.cantidad
                    # 🔥 Usamos UPDATE: no crea fila automática de auditoría
                    Producto.objects.filter(id=producto.id).update(stock_actual=nuevo_stock)
                    HistorialStock.objects.create(
                        producto=producto,
                        cantidad_anterior=producto.stock_actual,
                        cantidad_nueva=nuevo_stock,
                        motivo=f"Devolución por anulación de venta (Ticket #{venta.id})",
                        usuario=request.user,
                        tipo_ajuste='DEVOLUCION'
                    )
                    productos_devueltos.append(f"{detalle.cantidad}x {producto.nombre}")
            
            # 2. Marcar venta como anulada usando UPDATE
            Venta.objects.filter(id=venta.id).update(
                anulada=True,
                motivo_anulacion=motivo,
                fecha_anulacion=timezone.now()
            )
            
            # 3. Crear la Nota de Crédito
            NotaCredito.objects.create(
                venta=venta, usuario=request.user, motivo=motivo, monto_devuelto=venta.total
            )

            # 💸 4. REGISTRAR EGRESOS DE CAJA (Devolución de plata)
            # Revertimos CADA medio de pago original para dejar la caja simétrica
            egresos = []
            desglose = _parsear_desglose_mixto(venta)
            if desglose:
                monto_mp_f, monto_efectivo_f = desglose
                egresos = [
                    ('MERCADO_PAGO', monto_mp_f, f"Anulación de Venta #{venta.id} - Reintegro Mercado Pago"),
                    ('EFECTIVO', monto_efectivo_f, f"Anulación de Venta #{venta.id} - Reintegro Efectivo"),
                ]
            else:
                # Fallback: método principal de la venta (comportamiento original)
                metodo_pago_caja = 'EFECTIVO'
                if venta.medio_pago and venta.medio_pago.tipo == 'MERCADO_PAGO':
                    metodo_pago_caja = 'MERCADO_PAGO'
                egresos = [(metodo_pago_caja, venta.total, f"Anulación de Venta #{venta.id} - Reintegro")]

            if venta.total and venta.total > 0:
                for metodo_pago_caja, monto_egreso, descripcion_egreso in egresos:
                    egreso_caja = MovimientoCaja(
                        sesion_caja=sesion_abierta,
                        tipo='EGRESO',
                        metodo_pago=metodo_pago_caja,
                        concepto='ANULACION_VENTA',
                        monto=monto_egreso,
                        descripcion=descripcion_egreso,
                        venta_relacionada=venta
                    )
                    # El egreso es parte de la anulación: no debe generar un registro EGRESO_MANUAL aparte
                    egreso_caja._disable_audit = True
                    egreso_caja.save()
            
            # 5. 🔥 CREAR EL REGISTRO ÚNICO MAESTRO DE AUDITORÍA
            from .auditoria_service import AuditoriaService

            detalles_anulacion = {
                'cambios': {
                    'estado_venta': {'anterior': 'Activa', 'nuevo': 'Anulada'}
                },
                'motivo_anulacion': motivo,
                'monto_reintegrado': f"${venta.total}",
                'stock_repuesto': " | ".join(productos_devueltos) if productos_devueltos else "Ninguno (Servicios/Turnos)"
            }
            if desglose:
                detalles_anulacion['tipo_pago'] = 'Pago Mixto (Mercado Pago + Efectivo)'
                detalles_anulacion['monto_mercado_pago'] = f"${desglose[0]}"
                detalles_anulacion['monto_efectivo'] = f"${desglose[1]}"

            AuditoriaService.registrar(
                accion='ANULAR_VENTA',
                modelo_afectado='Venta',
                objeto_id=venta.id,
                detalles=detalles_anulacion,
                mensaje=motivo or '',
                usuario=request.user,
                contexto={
                    'operacion': 'anular_venta',
                    'motivo': motivo,
                    'monto_reintegrado': float(venta.total) if venta.total else 0,
                    'detalles_egreso': [float(e.monto) for e in egresos] if egresos else [],
                },
            )
            
            return Response({'success': True, 'message': 'Venta anulada, stock y caja restaurados correctamente.'}, status=status.HTTP_200_OK)
            
    except Venta.DoesNotExist:
        return Response({'error': 'Venta no encontrada.'}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        return Response({'error': f'Error interno: {str(e)}'}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def listar_notas_credito(request):
    """Devuelve el listado de Notas de Crédito generadas por ventas anuladas."""
    try:
        # Traemos las notas optimizando consultas con select_related y prefetch_related
        notas = NotaCredito.objects.select_related('venta', 'usuario')\
                                   .prefetch_related('venta__detalles__producto')\
                                   .order_by('-fecha')
        
        serializer = NotaCreditoSerializer(notas, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
    except Exception as e:
        print(f"Error obteniendo notas de crédito: {str(e)}")
        return Response({'error': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


# ================================
# MÉTODOS DE PAGO (NUEVA VISTA)
# ================================
class MetodoPagoListAPIView(generics.ListAPIView):
    queryset = MetodoPago.objects.filter(activo=True).order_by('nombre')
    serializer_class = MetodoPagoSerializer

#--------------
@api_view(['GET'])
@permission_classes([AllowAny])
def debug_ventas(request):
    """Endpoint para debug de ventas"""
    print("🔍 DEBUG VENTAS - Verificando base de datos")
    
    # 1. Contar ventas en la base de datos
    total_ventas = Venta.objects.count()
    print(f"📊 Total de ventas en BD: {total_ventas}")
    
    # 2. Obtener todas las ventas simples
    ventas_simple = Venta.objects.all().order_by('-id')
    print(f"📋 Ventas encontradas: {ventas_simple.count()}")
    
    ventas_data = []
    for v in ventas_simple:
        print(f"  - Venta {v.id}: {v.fecha} - ${v.total} - {v.tipo} - Anulada: {v.anulada}")
        ventas_data.append({
            'id': v.id,
            'fecha': v.fecha.isoformat() if v.fecha else None,
            'total': float(v.total) if v.total else 0,
            'tipo': v.tipo,
            'anulada': v.anulada,
            'cliente_id': v.cliente_id,
            'usuario_id': v.usuario_id,
            'medio_pago_id': v.medio_pago_id
        })
    
    # 3. Probar el serializer del ViewSet
    from .serializers import VentaSerializer
    try:
        ventas_complejas = Venta.objects.all()\
            .select_related('cliente', 'usuario', 'medio_pago')\
            .prefetch_related('detalles__producto', 'detalles__servicio')\
            .order_by('-fecha')
        
        serializer = VentaSerializer(ventas_complejas, many=True)
        print(f"✅ Serializer funciona - {len(serializer.data)} ventas serializadas")
    except Exception as e:
        print(f"❌ Error en serializer: {e}")
    
    return Response({
        'total_ventas': total_ventas,
        'ventas_simple': ventas_data,
        'mensaje': f'Hay {total_ventas} ventas en la base de datos'
    })

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def generar_comprobante_pdf(request, venta_id):
    datos_emision = obtener_datos_emision(request)
    venta = get_object_or_404(Venta, id=venta_id)
    # Solo administración/recepción pueden descargar comprobantes de venta.
    if not es_admin_o_recepcion(request.user):
        raise PermissionDenied('No tiene permiso para descargar este comprobante.')
    try:
        detalles = DetalleVenta.objects.filter(venta=venta)
        venta_data = VentaSerializer(venta).data

        pdf_content = generar_comprobante_venta(venta_data, detalles, datos_emision)

        response = HttpResponse(pdf_content, content_type='application/pdf')
        filename = f"Comprobante_Venta_{venta.id}.pdf"
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response

    except Exception as e:
        mensaje = f"Error generando comprobante: {str(e)}"
        pdf_error = generar_pdf_error(mensaje, datos_emision=datos_emision)
        return HttpResponse(pdf_error, content_type='application/pdf', status=500)
    
# ================================
# PEDIDOS
# ================================
# usuarios/views.py

class PedidoListCreateAPIView(generics.ListCreateAPIView):
    """
    Listar y crear pedidos.
    AL CREAR: Envía un correo HTML con diseño Premium al proveedor.
    """
    queryset = Pedido.objects.all()\
        .select_related('proveedor', 'usuario_creador')\
        .prefetch_related('detalles__producto')\
        .order_by('-fecha_pedido')
    serializer_class = PedidoSerializer
    permission_classes = [AllowAny]

    def perform_create(self, serializer):
        # 1. GUARDAR EL PEDIDO (Fuera del try/except para capturar errores de validación)
        usuario = self.request.user if self.request.user.is_authenticated else None
        pedido = serializer.save(usuario_creador=usuario)

        # 2. 📧 PREPARACIÓN DEL CORREO (Ahora sí, protegido por try/except)
        try:
            proveedor = pedido.proveedor
            
            if proveedor.email:
                print(f"🎨 Generando correo con diseño premium para: {proveedor.email}")
                
                # Link al portal
                link = f"http://localhost:5173/externo/pedido/{pedido.token}"
                asunto = f"📦 Solicitud de Pedido #{pedido.id} | HairSoft"
                
                fecha_formato = timezone.localtime(pedido.fecha_pedido).strftime("%d/%m/%Y a las %H:%M")
                
                # --- DISEÑO HTML "CHETO" (Tu diseño intacto) ---
                mensaje_html = f"""
                <!DOCTYPE html>
                <html lang="es">
                <body style="margin: 0; padding: 0; background-color: #f3f4f6; font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;">
                    
                    <table border="0" cellpadding="0" cellspacing="0" width="100%" style="background-color: #f3f4f6; padding: 40px 0;">
                        <tr>
                            <td align="center">
                                
                                <table border="0" cellpadding="0" cellspacing="0" width="600" style="background-color: #ffffff; border-radius: 16px; overflow: hidden; box-shadow: 0 10px 25px rgba(0,0,0,0.1);">
                                    
                                    <tr>
                                        <td style="background-color: #1e293b; padding: 30px 40px; text-align: center;">
                                            <h1 style="color: #ffffff; margin: 0; font-size: 28px; font-weight: 700; letter-spacing: 1px;">HairSoft</h1>
                                            <p style="color: #94a3b8; margin: 8px 0 0; font-size: 14px; text-transform: uppercase; letter-spacing: 2px;">Gestión de Compras</p>
                                        </td>
                                    </tr>

                                    <tr>
                                        <td style="padding: 40px;">
                                            <h2 style="color: #111827; margin-top: 0; font-size: 22px;">¡Hola, {proveedor.nombre}! 👋</h2>
                                            
                                            <p style="color: #4b5563; font-size: 16px; line-height: 1.6; margin-bottom: 25px;">
                                                Hemos generado una nueva orden de compra y necesitamos tu confirmación de <strong>stock y precios</strong> para proceder.
                                            </p>

                                            <table border="0" cellpadding="0" cellspacing="0" width="100%" style="background-color: #f8fafc; border: 1px solid #e2e8f0; border-radius: 12px; margin-bottom: 30px;">
                                                <tr>
                                                    <td style="padding: 20px;">
                                                        <p style="margin: 0; color: #64748b; font-size: 13px; text-transform: uppercase; font-weight: bold;">Referencia del Pedido</p>
                                                        <p style="margin: 5px 0 0; color: #0f172a; font-size: 20px; font-weight: 700;">#{pedido.id}</p>
                                                        <hr style="border: 0; border-top: 1px solid #e2e8f0; margin: 15px 0;">
                                                        <p style="margin: 0; color: #64748b; font-size: 13px; text-transform: uppercase; font-weight: bold;">Fecha de Emisión</p>
                                                        <p style="margin: 5px 0 0; color: #334155; font-size: 16px;">{fecha_formato}</p>
                                                    </td>
                                                </tr>
                                            </table>

                                            <p style="color: #4b5563; font-size: 16px; line-height: 1.6; margin-bottom: 30px; text-align: center;">
                                                Hacé clic en el botón de abajo para ver el detalle de los productos y confirmar la disponibilidad:
                                            </p>

                                            <table border="0" cellpadding="0" cellspacing="0" width="100%">
                                                <tr>
                                                    <td align="center">
                                                        <a href="{link}" target="_blank" style="background-color: #4f46e5; color: #ffffff; padding: 16px 32px; text-decoration: none; border-radius: 50px; font-weight: bold; font-size: 16px; display: inline-block; box-shadow: 0 4px 15px rgba(79, 70, 229, 0.4);">
                                                            🚀 Revisar y Confirmar Pedido
                                                        </a>
                                                    </td>
                                                </tr>
                                            </table>

                                            <p style="margin-top: 30px; font-size: 13px; color: #9ca3af; text-align: center;">
                                                Si el botón no funciona, copiá este enlace: <br>
                                                <a href="{link}" style="color: #4f46e5;">{link}</a>
                                            </p>
                                        </td>
                                    </tr>

                                    <tr>
                                        <td style="background-color: #f1f5f9; padding: 20px; text-align: center; border-top: 1px solid #e2e8f0;">
                                            <p style="margin: 0; font-size: 12px; color: #64748b;">
                                                © 2025 HairSoft - Sistema de Gestión.<br>
                                                Este correo fue enviado automáticamente.
                                            </p>
                                        </td>
                                    </tr>
                                </table>
                                
                                <p style="margin-top: 20px; font-size: 12px; color: #9ca3af;">Enviado a través de HairSoft Platform</p>

                            </td>
                        </tr>
                    </table>
                </body>
                </html>
                """

                # Texto plano (Fallback)
                mensaje_plano = f"Hola {proveedor.nombre}, tenés un nuevo pedido #{pedido.id}. Ingresá aquí: {link}"

                # Enviar
                send_mail(
                    subject=asunto,
                    message=mensaje_plano,
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[proveedor.email],
                    html_message=mensaje_html,
                    fail_silently=False,
                )
                
                # 3. Actualizar Estado
                pedido.estado = 'ENVIADO'
                pedido.save()
                print("✅ Correo PREMIUM enviado correctamente.")

            else:
                print("⚠️ Proveedor sin email. Pedido guardado como PENDIENTE.")

        except Exception as e:
            print(f"❌ Error en el proceso de envío de correo: {e}")
            # No hacemos raise para no bloquear la creación del pedido si falla el mail
            # Pero el pedido YA SE GUARDÓ correctamente en el paso 1.

class PedidoRetrieveUpdateDestroyAPIView(generics.RetrieveUpdateDestroyAPIView):
    """Detalle, actualizar y eliminar pedidos"""
    queryset = Pedido.objects.all()\
        .select_related('proveedor', 'usuario_creador')\
        .prefetch_related('detalles__producto')
    serializer_class = PedidoSerializer
    permission_classes = [IsAuthenticated]

@api_view(['GET'])
@permission_classes([AllowAny])
def buscar_pedidos(request):
    """Buscar pedidos por diferentes criterios - VERSIÓN MEJORADA"""
    try:
        pedido_id = request.GET.get('id')
        proveedor_id = request.GET.get('proveedor_id')
        estado = request.GET.get('estado')
        fecha_desde = request.GET.get('fecha_desde')
        fecha_hasta = request.GET.get('fecha_hasta')

        # ✅ MEJORA: Cargar más eficientemente los detalles
        pedidos = Pedido.objects.all()\
            .select_related('proveedor', 'usuario_creador')\
            .prefetch_related('detalles__producto')\
            .order_by('-fecha_pedido')

        # Aplicar filtros
        if pedido_id:
            try:
                pedidos = pedidos.filter(id=int(pedido_id))
            except ValueError:
                return Response({'error': 'ID de pedido inválido'}, status=400)
                
        if proveedor_id:
            try:
                pedidos = pedidos.filter(proveedor_id=int(proveedor_id))
            except ValueError:
                return Response({'error': 'ID de proveedor inválido'}, status=400)
                
        if estado:
            # Validar que el estado sea uno de los permitidos
            estados_permitidos = ['PENDIENTE', 'CONFIRMADO', 'ENTREGADO', 'CANCELADO', 'PARCIAL']
            if estado.upper() in estados_permitidos:
                pedidos = pedidos.filter(estado=estado.upper())
            else:
                return Response({'error': f'Estado inválido. Estados permitidos: {", ".join(estados_permitidos)}'}, status=400)
                
        if fecha_desde:
            try:
                fecha_d = datetime.strptime(fecha_desde, "%Y-%m-%d").date()
                pedidos = pedidos.filter(fecha_pedido__date__gte=fecha_d)
            except ValueError:
                return Response({'error': 'Formato de fecha desde inválido. Use YYYY-MM-DD'}, status=400)
                
        if fecha_hasta:
            try:
                fecha_h = datetime.strptime(fecha_hasta, "%Y-%m-%d").date()
                pedidos = pedidos.filter(fecha_pedido__date__lte=fecha_h)
            except ValueError:
                return Response({'error': 'Formato de fecha hasta inválido. Use YYYY-MM-DD'}, status=400)

        print(f"🔍 Filtros aplicados - ID: {pedido_id}, Proveedor: {proveedor_id}, Estado: {estado}")
        print(f"📅 Fechas - Desde: {fecha_desde}, Hasta: {fecha_hasta}")
        print(f"📊 Resultados: {pedidos.count()} pedidos encontrados")

        # ✅ DEBUG: Verificar que los detalles se carguen
        if pedidos.exists():
            primer_pedido = pedidos.first()
            print(f"🔍 Primer pedido - ID: {primer_pedido.id}, Detalles count: {primer_pedido.detalles.count()}")
            if primer_pedido.detalles.exists():
                primer_detalle = primer_pedido.detalles.first()
                print(f"🔍 Primer detalle - Producto: {primer_detalle.producto.nombre}, Cantidad: {primer_detalle.cantidad}")

        serializer = PedidoBusquedaSerializer(pedidos, many=True)
        
        # ✅ DEBUG: Verificar datos serializados
        if serializer.data and len(serializer.data) > 0:
            print(f"✅ Datos serializados - Primer pedido detalles: {serializer.data[0].get('detalles', [])}")
        
        return Response(serializer.data)

    except Exception as e:
        print(f"❌ Error en buscar_pedidos: {e}")
        import traceback
        print(f"🔍 Traceback: {traceback.format_exc()}")
        return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

@api_view(['POST'])
@permission_classes([AllowAny])
def cancelar_pedido(request, pedido_id):
    """Cancelar un pedido a proveedor, guardar motivo y notificar"""
    try:
        pedido = get_object_or_404(Pedido, id=pedido_id)
        
        if not pedido.puede_ser_cancelado():
            return Response({
                'error': 'No se puede cancelar el pedido. Solo se permiten pedidos PENDIENTES o CONFIRMADOS.'
            }, status=status.HTTP_400_BAD_REQUEST)

        # 1. Atrapamos lo que mandaste desde el Select de Vue
        motivo_codigo = request.data.get('motivo', 'OTRO')
        observaciones = request.data.get('observaciones', 'Sin observaciones')

        # 2. Traducimos el código a texto legible
        mapa_motivos = {
            'ERROR_ADMINISTRATIVO': 'Error administrativo en la orden',
            'AJUSTE_INVENTARIO': 'Ajuste interno / Stock ya no requerido',
            'INCUMPLIMIENTO_PLAZOS': 'Incumplimiento de plazos de entrega',
            'FALTA_DISPONIBILIDAD': 'Falta de disponibilidad confirmada por proveedor',
            'OTRO': 'Otros motivos operacionales'
        }
        motivo_texto = mapa_motivos.get(motivo_codigo, motivo_codigo)

        # 3. Guardamos esto en las observaciones del pedido para que te quede el registro
        nota_cancelacion = f"\n\n[❌ CANCELADO] Motivo: {motivo_texto} | Detalle: {observaciones}"
        pedido.observaciones = f"{pedido.observaciones or ''}{nota_cancelacion}".strip()

        # 4. Cambiamos el estado (usa tu método existente)
        pedido.cancelar_pedido() 

        # 5. Disparamos el correo por Celery
        try:
            from usuarios.tasks import enviar_email_cancelacion_proveedor
            enviar_email_cancelacion_proveedor.delay(pedido.id, motivo_texto, observaciones)
            print("🚀 Orden de enviar email de cancelación enviada a Celery.")
        except Exception as celery_err:
            print(f"⚠️ Error al llamar a Celery: {celery_err}")

        return Response({
            'message': 'Pedido cancelado y notificado al proveedor.',
            'pedido_id': pedido.id,
            'estado': pedido.estado
        })

    except Pedido.DoesNotExist:
        return Response({'error': 'Pedido no encontrado'}, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

@api_view(['POST'])
@permission_classes([AllowAny])
def recibir_pedido(request, pedido_id):
    sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
    if not sesion_abierta:
        return Response({'error': 'Debe abrir una caja para registrar el pago al proveedor.'}, status=400)

    try:
        pedido = get_object_or_404(Pedido, id=pedido_id)
        
        if pedido.estado not in ['CONFIRMADO', 'EN_CAMINO']:
            return Response({'error': 'El pedido debe estar CONFIRMADO o EN_CAMINO para recibirse.'}, status=400)

        # 💳 MEDIO DE PAGO del egreso (fallback a EFECTIVO para compatibilidad con llamadas antiguas)
        metodo_pago = (request.data.get('metodo_pago') or 'EFECTIVO').upper()
        if metodo_pago not in ('EFECTIVO', 'MERCADO_PAGO'):
            return Response({'error': f'Medio de pago inválido: {metodo_pago}. Use EFECTIVO o MERCADO_PAGO.'}, status=400)

        with transaction.atomic():
            for detalle in pedido.detalles.all():
                producto = detalle.producto
                if not producto:
                    continue

                # 1. ACTUALIZACIÓN DE STOCK
                stock_anterior = producto.stock_actual # 🔥 Rescatamos stock viejo
                producto.stock_actual += detalle.cantidad
                
                # 🔥 AGREGADO: HISTORIAL DE STOCK POR COMPRA 🔥
                from .models import HistorialStock
                HistorialStock.objects.create(
                    producto=producto,
                    cantidad_anterior=stock_anterior,
                    cantidad_nueva=producto.stock_actual,
                    motivo=f"Ingreso por compra (Pedido #{pedido.id})",
                    usuario=request.user,
                    tipo_ajuste='COMPRA'
                )
                
                # 2. LÓGICA DE PROTECCIÓN DE PRECIOS
                costo_nuevo = detalle.precio_unitario
                
                if costo_nuevo and costo_nuevo > 0:
                    try:
                        # Buscamos la lista de precios de este proveedor para este producto
                        lista = ListaPrecioProveedor.objects.get(
                            proveedor=pedido.proveedor, 
                            producto=producto
                        )
                        
                        margen = lista.margen_ganancia
                        precio_actual_venta = producto.precio if producto.precio else 0

                        # Margen 0 = usar el precio que pasó el proveedor (caso explícito,
                        # aunque baje). Con margen > 0 rige la regla de oro: el precio de
                        # venta nunca baja, solo sube para mantener la ganancia.
                        if margen == 0:
                            precio_nuevo_calculado = costo_nuevo
                            motivo_precio = f"Precio igual al costo del proveedor (margen 0) en Pedido #{pedido.id}"
                        else:
                            precio_nuevo_calculado = costo_nuevo * (1 + (margen / 100))
                            motivo_precio = f"Aumento automático por compra en Pedido #{pedido.id}"

                        if margen == 0 or precio_nuevo_calculado > precio_actual_venta:
                            # Registramos en el Historial antes de cambiar
                            HistorialPrecios.objects.create(
                                lista_precio=lista,
                                precio_anterior=precio_actual_venta,
                                precio_nuevo=precio_nuevo_calculado,
                                margen_anterior=lista.margen_ganancia,
                                margen_nuevo=lista.margen_ganancia,
                                motivo=motivo_precio
                            )
                            
                            # Actualizamos el precio final de venta en el Producto
                            producto.precio = precio_nuevo_calculado
                        
                        # Siempre actualizamos el precio_base (costo) en la lista del proveedor
                        lista.precio_base = costo_nuevo
                        lista.save()

                    except ListaPrecioProveedor.DoesNotExist:
                        # Si no hay lista, solo sumamos stock (no sabemos qué margen aplicar)
                        print(f"⚠️ No hay ListaPrecioProveedor para {producto.nombre}")

                producto.save()
            
            # 3. FINALIZAR PEDIDO
            pedido.estado = 'ENTREGADO'
            pedido.fecha_recepcion = timezone.now()
            pedido.save()

            # 💵 REGISTRAR EGRESO DE CAJA
            if pedido.total and pedido.total > 0:
                nombre_metodo = 'Mercado Pago' if metodo_pago == 'MERCADO_PAGO' else 'Efectivo'
                # 🔥 Validar que el pago al proveedor no deje el saldo del método seleccionado en negativo
                ok, disponible, faltante = validar_egreso_saldo(sesion_abierta, metodo_pago, pedido.total)
                if not ok:
                    raise Exception(
                        f"Saldo insuficiente de {nombre_metodo}. Disponible: ${float(disponible):,.2f}. "
                        f"Egreso: ${float(pedido.total):,.2f}. Faltan: ${float(faltante):,.2f}. "
                        f"Registrá primero un ingreso (ej. Aporte del dueño) y volvé a recibir el pedido."
                    )

                MovimientoCaja.objects.create(
                    sesion_caja=sesion_abierta,
                    tipo='EGRESO',
                    metodo_pago=metodo_pago,
                    concepto='PAGO_PROVEEDOR',
                    monto=pedido.total,
                    descripcion=f"Pago Pedido #{pedido.id} a {pedido.proveedor.nombre}",
                    pedido_proveedor_relacionado=pedido
                )

        return Response({'message': 'Mercadería recibida. Stock y Precios actualizados automáticamente.'})

    except Exception as e:
        print(f"❌ Error en recibir_pedido: {e}")
        return Response({'error': str(e)}, status=400)
    
@api_view(['GET'])
@permission_classes([AllowAny])
def pedidos_pendientes_recepcion(request):
    """Obtener lista de pedidos pendientes de recepción"""
    try:
        pedidos = Pedido.objects.filter(estado__in=['CONFIRMADO', 'EN_CAMINO', 'PARCIAL'])\
            .select_related('proveedor', 'usuario_creador')\
            .prefetch_related('detalles__producto')\
            .order_by('fecha_pedido')

        serializer = PedidoSerializer(pedidos, many=True)
        return Response(serializer.data)

    except Exception as e:
        return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

@api_view(['GET'])
@permission_classes([AllowAny])
def pedidos_para_cancelar(request):
    """Obtener lista de pedidos que pueden ser cancelados"""
    try:
        pedidos = Pedido.objects.filter(estado='PENDIENTE')\
            .select_related('proveedor', 'usuario_creador')\
            .prefetch_related('detalles__producto')\
            .order_by('fecha_pedido')

        serializer = PedidoSerializer(pedidos, many=True)
        return Response(serializer.data)

    except Exception as e:
        return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

@api_view(['GET'])
@permission_classes([AllowAny])
def datos_crear_pedido(request):
    """Obtener proveedores activos, productos y categorías para crear pedidos"""
    try:
        proveedores_activos = Proveedor.objects.filter(estado='ACTIVO')
        productos = Producto.objects.all().select_related('categoria').prefetch_related('proveedores')
        categorias = CategoriaProducto.objects.all().order_by('nombre')
        
        proveedores_data = ProveedorSerializer(proveedores_activos, many=True).data
        productos_data = ProductoSerializer(productos, many=True).data
        categorias_data = CategoriaProductoSerializer(categorias, many=True).data
        
        return Response({
            'proveedores': proveedores_data,
            'productos': productos_data,
            'categorias': categorias_data  # ✅ NUEVO: Incluir categorías
        })

    except Exception as e:
        return Response({'error': str(e)}, status=status.HTTP_400_BAD_REQUEST)

@api_view(['POST'])
@permission_classes([AllowAny]) # Ajustá según necesites
def enviar_pedido_proveedor(request, pedido_id):
    """
    Envía un correo al proveedor con el link único para gestionar el pedido.
    Usa la configuración SMTP que ya tenés en settings.py.
    """
    try:
        pedido = get_object_or_404(Pedido, id=pedido_id)
        proveedor = pedido.proveedor
        
        if not proveedor.email:
            return Response({'error': 'El proveedor no tiene email cargado'}, status=400)

        # Generamos el link (Asumiendo que tu Vue corre en puerto 5173)
        # Ajustá la URL base si en producción es distinta
        link = f"http://localhost:5173/externo/pedido/{pedido.token}"
        
        asunto = f"Nuevo Pedido de HairSoft #{pedido.id}"
        mensaje = f"""
        Hola {proveedor.nombre},
        
        Te enviamos un nuevo pedido de mercadería.
        Por favor, ingresá al siguiente link para confirmar stock y precios:
        
        {link}
        
        Gracias,
        El equipo de HairSoft.
        """
        
        # Enviar mail usando TU configuración actual
        send_mail(
            asunto,
            mensaje,
            settings.EMAIL_HOST_USER, # Usa tu usuario de Mailtrap actual
            [proveedor.email],
            fail_silently=False,
        )
        
        # Actualizamos estado
        pedido.estado = 'ENVIADO'
        pedido.save()
        
        return Response({'message': f'Correo enviado a {proveedor.email}'})

    except Exception as e:
        return Response({'error': str(e)}, status=500)

# ==============================================================================
# GESTIÓN EXTERNA DE PEDIDOS (PARA EL PROVEEDOR) - SIN LOGIN REQUERIDO
# ==============================================================================
@api_view(['GET'])
@permission_classes([AllowAny]) # Pública para que entre con el token
def obtener_pedido_externo(request, token):
    """
    Permite al proveedor ver el pedido usando solo el token del link.
    """
    try:
        # Buscamos por el token UUID
        pedido = get_object_or_404(Pedido, token=token)
        
        # Reutilizamos tu serializer existente, funciona perfecto
        serializer = PedidoSerializer(pedido)
        return Response(serializer.data)
    except Exception as e:
        return Response({'error': 'Pedido no encontrado o enlace inválido'}, status=404)

@api_view(['POST'])
@permission_classes([AllowAny]) # Pública para que el proveedor acceda sin login
def confirmar_pedido_externo(request, token):
    """
    El proveedor propone cantidades, precios y FECHA ESTIMADA DE ENTREGA.
    """
    try:
        pedido = get_object_or_404(Pedido, token=token)
        
        # Validamos que el pedido esté en un estado respondible
        if pedido.estado not in ['ENVIADO', 'PENDIENTE']:
            return Response({'error': 'Este pedido ya fue respondido o no está disponible.'}, status=400)

        # Recibimos los datos del frontend
        datos_recibidos = request.data.get('detalles', [])
        comentarios = request.data.get('comentarios', '')
        fecha_entrega = request.data.get('fecha_entrega') # 📅 NUEVO: Capturamos la fecha

        with transaction.atomic():
            for item in datos_recibidos:
                detalle_id = item.get('id')
                detalle = pedido.detalles.filter(id=detalle_id).first()
                
                if detalle:
                    # Actualizamos con lo que el proveedor realmente tiene
                    if item.get('cantidad') is not None:
                        detalle.cantidad = int(item.get('cantidad'))
                    
                    if item.get('precio_unitario') is not None:
                        detalle.precio_unitario = float(item.get('precio_unitario'))
                    
                    if detalle.precio_unitario and detalle.cantidad:
                        detalle.subtotal = detalle.cantidad * detalle.precio_unitario
                    
                    detalle.save()
            
            # Guardamos comentarios
            if comentarios:
                pedido.observaciones = f"{pedido.observaciones or ''}\n\n[Proveedor]: {comentarios}".strip()

            # 📅 GUARDAMOS LA FECHA ELEGIDA EN EL MODELO
            if fecha_entrega:
                pedido.fecha_esperada_recepcion = fecha_entrega

            # Recalculamos total y frenamos el pedido en COTIZADO para tu revisión
            pedido.total = pedido.calcular_total()
            pedido.estado = 'COTIZADO' 
            pedido.save()

        return Response({
            'message': '¡Gracias! Su cotización fue enviada exitosamente para evaluación.',
            'nuevo_estado': pedido.estado
        })

    except Exception as e:
        print(f"Error confirmando pedido: {e}")
        return Response({'error': str(e)}, status=500)

@api_view(['POST'])
@permission_classes([AllowAny]) # Pública para que el proveedor acceda con el token
def marcar_en_camino_externo(request, token):
    """
    El proveedor hace clic en el botón 'Despachar' de su portal web.
    """
    try:
        pedido = get_object_or_404(Pedido, token=token)
        
        if pedido.estado != 'CONFIRMADO':
            return Response({'error': 'El pedido debe estar Confirmado por la administración para poder despacharlo.'}, status=400)

        pedido.estado = 'EN_CAMINO'
        pedido.save()

        # 🔥 DISPARADOR DE NOTIFICACIÓN: PEDIDO DESPACHADO 🔥
        from usuarios.models import Notificacion
        Notificacion.objects.create(
            tipo='PROVEEDOR',
            mensaje=f'El proveedor {pedido.proveedor.nombre} despachó el pedido #{pedido.id}.',
            link='/pedidos'
        )

        return Response({'message': '¡Gracias! El local ya sabe que el pedido está en camino.'})

    except Exception as e:
        return Response({'error': str(e)}, status=500)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def evaluaciones_compras_unificadas(request):
    """
    Devuelve una lista combinada de Licitaciones y Pedidos Manuales.
    Calcula automáticamente los 'dias_entrega' para los pedidos manuales.
    """
    datos = []
    from django.utils import timezone
    hoy = timezone.now().date()

    # 1. Licitaciones Automáticas (SolicitudPresupuesto)
    solicitudes = SolicitudPresupuesto.objects.exclude(estado='CERRADA_ARCHIVADA')\
                                              .select_related('producto')\
                                              .prefetch_related('cotizaciones__proveedor')
    
    for sol in solicitudes:
        datos.append({
            "id": sol.id,
            "tipo_solicitud": "AUTOMATICA",
            "producto_nombre": sol.producto.nombre,
            "producto_stock": sol.producto.stock_actual,
            "cantidad_requerida": sol.cantidad_requerida,
            "fecha_creacion": sol.fecha_creacion,
            "estado": sol.estado,
            "cotizaciones": [
                {
                    "id": c.id,
                    "proveedor_nombre": c.proveedor.nombre if c.proveedor else "Desconocido",
                    "respondio": c.respondio,
                    "cantidad_ofertada": c.cantidad_ofertada,
                    "precio_ofrecido": c.precio_ofrecido,
                    "dias_entrega": c.dias_entrega,
                    "rechazada": c.rechazada,
                    "es_la_mejor": c.es_la_mejor
                } for c in sol.cotizaciones.all()
            ]
        })

    # 2. Pedidos Manuales
    # 🔥 CORRECCIÓN: Agregamos ENTREGADO para que no desaparezcan del historial
    # 🔥 CORRECCIÓN ADJUDICACIÓN: Una fila por PEDIDO (no por detalle). La cotización
    #    y la adjudicación operan a nivel de pedido completo (el proveedor cotiza todo
    #    el pedido y la aprobación confirma el pedido entero). Cada producto del pedido
    #    se expone en 'productos' para mostrarlos juntos en el detalle.
    pedidos_manuales = Pedido.objects.filter(estado__in=['ENVIADO', 'COTIZADO', 'CONFIRMADO', 'ENTREGADO'])\
                                     .prefetch_related('detalles__producto', 'proveedor')
    
    for ped in pedidos_manuales:
        dias_calculados = 0
        if ped.fecha_esperada_recepcion:
            diferencia = ped.fecha_esperada_recepcion - hoy
            dias_calculados = max(0, diferencia.days)

        # 🔥 CORRECCIÓN: Si está Confirmado o ya Entregado, lo mostramos como CERRADA
        estado_vista = "PENDIENTE"
        if ped.estado == 'COTIZADO':
            estado_vista = "COTIZADO"
        elif ped.estado in ['CONFIRMADO', 'ENTREGADO']:
            estado_vista = "CERRADA"

        detalles = list(ped.detalles.all())
        total_unidades = sum(det.cantidad for det in detalles)

        # Resumen del pedido: si tiene varios productos, mostramos el primero + "+N más"
        primer_nombre = detalles[0].producto.nombre if detalles else "Sin productos"
        if len(detalles) > 1:
            producto_nombre = f"{primer_nombre} +{len(detalles) - 1} más"
        else:
            producto_nombre = primer_nombre

        productos = [
            {
                "id": det.id,
                "producto_nombre": det.producto.nombre,
                "producto_stock": det.producto.stock_actual,
                "cantidad": det.cantidad,
                "precio_unitario": det.precio_unitario,
                "precio_total": det.subtotal if det.subtotal else (det.precio_unitario * det.cantidad if det.precio_unitario else 0),
            } for det in detalles
        ]

        datos.append({
            "id": f"manual_{ped.id}",
            "pedido_real_id": ped.id,
            "tipo_solicitud": "MANUAL", 
            "producto_nombre": producto_nombre,
            "producto_stock": min((det.producto.stock_actual for det in detalles), default=0),
            "cantidad_requerida": total_unidades,
            "productos": productos,
            "fecha_creacion": ped.fecha_pedido,
            "estado": estado_vista, 
            "cotizaciones": [
                {
                    "id": ped.id,
                    "proveedor_nombre": ped.proveedor.nombre,
                    # Si ya no está en 'ENVIADO', es porque respondió
                    "respondio": ped.estado != 'ENVIADO',
                    "cantidad_ofertada": total_unidades,
                    "precio_ofrecido": ped.total,
                    "dias_entrega": dias_calculados,
                    "rechazada": False,
                    # Es la mejor/ganadora si ya se confirmó o entregó
                    "es_la_mejor": ped.estado in ['CONFIRMADO', 'ENTREGADO']
                }
            ]
        })

    datos.sort(key=lambda x: x['fecha_creacion'], reverse=True)
    return Response(datos, status=200)

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def aprobar_pedido_manual(request, pedido_id):
    """Pasa un pedido manual de COTIZADO a CONFIRMADO y notifica al proveedor"""
    try:
        with transaction.atomic():
            pedido = Pedido.objects.select_for_update().get(id=pedido_id)
            if pedido.estado != 'COTIZADO':
                return Response({'error': f'El pedido está en estado {pedido.estado}, no se puede aprobar.'}, status=400)
            
            pedido.estado = 'CONFIRMADO'
            pedido.save()
            
        try:
            from usuarios.tasks import enviar_email_pedido_confirmado
            enviar_email_pedido_confirmado.delay(pedido.id)
            print(f"🚀 Tarea de email de aprobación enviada a Celery para el pedido {pedido.id}")
        except Exception as celery_err:
            print(f"⚠️ Error al llamar a Celery: {celery_err}")

        return Response({'message': 'Presupuesto manual aprobado exitosamente. ¡Orden confirmada!'})
        
    except Pedido.DoesNotExist:
        return Response({'error': 'Pedido no encontrado'}, status=404)
    except Exception as e:
        return Response({'error': str(e)}, status=500)
    
#-----TEMPORAAAAAAAALLLLLL

@api_view(['POST'])
@permission_classes([AllowAny])
def debug_crear_pedido(request):
    """Endpoint temporal para debug de creación de pedidos"""
    try:
        print("🔍 DEBUG: Datos recibidos:", request.data)
        
        # Verificar que hay un usuario disponible
        usuario = Usuario.objects.filter(estado='ACTIVO').first()
        if not usuario:
            # Crear usuario temporal
            rol = Rol.objects.filter(nombre__iexact='administrador').first()
            if not rol:
                rol = Rol.objects.create(nombre='Administrador', descripcion='Rol debug')
            
            usuario = Usuario.objects.create(
                nombre='Debug', 
                apellido='User',
                dni='88888888',
                correo='debug@temp.com',
                contrasena='temp',
                rol=rol,
                estado='ACTIVO'
            )
        
        # Crear pedido manualmente
        from django.db import transaction
        
        with transaction.atomic():
            pedido = Pedido.objects.create(
                proveedor_id=request.data.get('proveedor'),
                observaciones=request.data.get('observaciones', ''),
                usuario_creador=usuario
            )
            
            # Crear detalles
            total = 0
            for detalle in request.data.get('detalles', []):
                detalle_obj = DetallePedido.objects.create(
                    pedido=pedido,
                    producto_id=detalle.get('producto'),
                    cantidad=detalle.get('cantidad', 1),
                    precio_unitario=detalle.get('precio_unitario', 0),
                    subtotal=detalle.get('cantidad', 1) * detalle.get('precio_unitario', 0)
                )
                total += detalle_obj.subtotal
            
            pedido.total = total
            pedido.save()
        
        return Response({
            'status': 'ok',
            'message': 'Pedido creado en modo debug',
            'pedido_id': pedido.id
        })
        
    except Exception as e:
        print(f"❌ Error en debug_crear_pedido: {e}")
        import traceback
        print(f"🔍 Traceback: {traceback.format_exc()}")
        return Response({'error': str(e)}, status=500)


# ===========================================
# PROPUESTA Y CONFIRMACIÓN DE PRECIOS
# ===========================================

@api_view(['POST'])
@permission_classes([AllowAny])
def proponer_precios(request, pedido_id):
    """
    El proveedor propone precios para cada detalle del pedido.
    """
    try:
        pedido = get_object_or_404(Pedido, id=pedido_id)
        detalles_data = request.data.get('detalles', [])

        if not detalles_data:
            return Response({'error': 'Debe enviar los detalles con precios.'}, status=400)

        for d in detalles_data:
            detalle = pedido.detalles.get(id=d['id'])
            precio_propuesto = d.get('precio_propuesto')

            if precio_propuesto is None:
                return Response({'error': f'Falta precio_propuesto para el detalle {d["id"]}'}, status=400)

            detalle.precio_propuesto = precio_propuesto
            detalle.subtotal = detalle.cantidad * precio_propuesto
            detalle.save()

        return Response({'mensaje': 'Precios propuestos guardados correctamente.'})

    except DetallePedido.DoesNotExist:
        return Response({'error': 'Uno de los detalles no existe.'}, status=404)
    except Exception as e:
        return Response({'error': str(e)}, status=400)

@api_view(['POST'])
@permission_classes([AllowAny])
def confirmar_precios(request, pedido_id):
    """
    El comercio confirma los precios propuestos, actualiza totales y notifica al proveedor.
    """
    try:
        pedido = get_object_or_404(Pedido, id=pedido_id)
        total = 0

        for detalle in pedido.detalles.all():
            if detalle.precio_propuesto is not None:
                detalle.precio_unitario = detalle.precio_propuesto
                detalle.subtotal = detalle.cantidad * detalle.precio_unitario
                detalle.save()
            total += detalle.subtotal

        pedido.total = total
        pedido.estado = 'CONFIRMADO'
        pedido.save()

        try:
            from usuarios.tasks import enviar_email_pedido_confirmado
            enviar_email_pedido_confirmado.delay(pedido.id)
            print(f"🚀 Tarea de email de aprobación enviada a Celery para el pedido {pedido.id}")
        except Exception as celery_err:
            print(f"⚠️ Error al llamar a Celery: {celery_err}")

        return Response({
            'mensaje': 'Precios confirmados correctamente y proveedor notificado.',
            'pedido_id': pedido.id,
            'total': pedido.total
        })

    except Exception as e:
        return Response({'error': str(e)}, status=400)

####proveedores
class ListaPrecioProveedorViewSet(viewsets.ModelViewSet):
    queryset = ListaPrecioProveedor.objects.all()
    serializer_class = ListaPrecioProveedorSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        """Filtra por proveedor y producto si se especifican"""
        queryset = super().get_queryset()
        
        proveedor_id = self.request.query_params.get('proveedor_id')
        if proveedor_id:
            queryset = queryset.filter(proveedor_id=proveedor_id)
            
        producto_id = self.request.query_params.get('producto_id')
        if producto_id:
            queryset = queryset.filter(producto_id=producto_id)
            
        solo_activos = self.request.query_params.get('activos', 'true').lower() == 'true'
        if solo_activos:
            queryset = queryset.filter(activo=True)
            
        return queryset

    @action(detail=False, methods=['get'])
    def por_proveedor(self, request):
        """Obtiene todas las listas de precios de un proveedor específico"""
        proveedor_id = request.query_params.get('proveedor_id')
        if not proveedor_id:
            return Response(
                {'error': 'Se requiere el parámetro proveedor_id'}, 
                status=status.HTTP_400_BAD_REQUEST
            )
            
        proveedor = get_object_or_404(Proveedor, id=proveedor_id)
        listas = self.get_queryset().filter(proveedor=proveedor, activo=True)
        serializer = self.get_serializer(listas, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['post'])
    def desactivar(self, request, pk=None):
        """Desactiva una lista de precios"""
        lista_precio = self.get_object()
        lista_precio.activo = False
        lista_precio.save()
        
        return Response({
            'message': 'Lista de precios desactivada correctamente',
            'lista_id': lista_precio.id
        })

    @action(detail=False, methods=['post'])
    def actualizar_masivo(self, request):
        """Actualización masiva de listas de precios"""
        serializer = ActualizarListaPreciosSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
            
        proveedor_id = serializer.validated_data['proveedor_id']
        precios_data = serializer.validated_data['precios']
        
        try:
            with transaction.atomic():
                proveedor = Proveedor.objects.get(id=proveedor_id)
                actualizados = 0
                creados = 0
                
                for precio_item in precios_data:
                    producto_id = precio_item.get('producto_id')
                    precio_base = precio_item.get('precio_base')
                    margen_ganancia = precio_item.get('margen_ganancia', 30.0)
                    
                    producto = Producto.objects.get(id=producto_id)
                    
                    # Buscar si ya existe una lista activa
                    lista_existente = ListaPrecioProveedor.objects.filter(
                        proveedor=proveedor,
                        producto=producto,
                        activo=True
                    ).first()
                    
                    if lista_existente:
                        # Crear registro en historial antes de actualizar
                        HistorialPrecios.objects.create(
                            lista_precio=lista_existente,
                            precio_anterior=lista_existente.precio_base,
                            precio_nuevo=precio_base,
                            margen_anterior=lista_existente.margen_ganancia,
                            margen_nuevo=margen_ganancia,
                            usuario=request.user,
                            motivo=precio_item.get('motivo', 'Actualización masiva')
                        )
                        
                        # Actualizar lista existente
                        lista_existente.precio_base = precio_base
                        lista_existente.margen_ganancia = margen_ganancia
                        lista_existente.save()
                        actualizados += 1
                    else:
                        # Crear nueva lista
                        ListaPrecioProveedor.objects.create(
                            proveedor=proveedor,
                            producto=producto,
                            precio_base=precio_base,
                            margen_ganancia=margen_ganancia
                        )
                        creados += 1
                
                return Response({
                    'message': f'Listas de precios actualizadas: {actualizados} actualizadas, {creados} nuevas',
                    'actualizados': actualizados,
                    'creados': creados
                })
                
        except Exception as e:
            return Response(
                {'error': f'Error en actualización masiva: {str(e)}'}, 
                status=status.HTTP_400_BAD_REQUEST
            )


class HistorialPreciosViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = HistorialPrecios.objects.all().select_related(
        'lista_precio', 'lista_precio__proveedor', 'lista_precio__producto', 'usuario'
    ).order_by('-fecha_cambio')
    
    serializer_class = HistorialPreciosSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        """Filtra por lista de precios o proveedor"""
        queryset = super().get_queryset()
        
        lista_precio_id = self.request.query_params.get('lista_precio_id')
        if lista_precio_id:
            queryset = queryset.filter(lista_precio_id=lista_precio_id)
            
        proveedor_id = self.request.query_params.get('proveedor_id')
        if proveedor_id:
            queryset = queryset.filter(lista_precio__proveedor_id=proveedor_id)
            
        producto_id = self.request.query_params.get('producto_id')
        if producto_id:
            queryset = queryset.filter(lista_precio__producto_id=producto_id)
            
        return queryset


# Servicio para cálculo de precios por volumen
class PreciosService:
    @staticmethod
    def calcular_precio_sugerido(proveedor_id, producto_id, cantidad):
        """Calcula precio sugerido basado en volumen"""
        try:
            lista_precio = ListaPrecioProveedor.objects.get(
                proveedor_id=proveedor_id,
                producto_id=producto_id,
                activo=True
            )
            
            precio_base = lista_precio.precio_base
            margen_base = lista_precio.margen_ganancia
            
            # Aplicar descuento por volumen
            descuento_volumen = PreciosService._calcular_descuento_volumen(cantidad)
            margen_final = margen_base * (1 - descuento_volumen / 100)
            
            precio_sugerido = precio_base * (1 + (margen_final / 100))
            
            return {
                'precio_base': float(precio_base),
                'precio_sugerido': float(precio_sugerido),
                'margen_aplicado': float(margen_final),
                'descuento_volumen': float(descuento_volumen),
                'lista_precio_id': lista_precio.id
            }
            
        except ListaPrecioProveedor.DoesNotExist:
            return None

    @staticmethod
    def _calcular_descuento_volumen(cantidad):
        """Calcula el descuento aplicable por volumen de compra"""
        if cantidad >= 100:
            return 15.0  # 15% de descuento
        elif cantidad >= 50:
            return 10.0  # 10% de descuento
        elif cantidad >= 25:
            return 5.0   # 5% de descuento
        else:
            return 0.0   # Sin descuento


# Vistas para cálculo de precios
@api_view(['POST'])
def calcular_precios_pedido(request):
    """Calcula precios sugeridos para un pedido"""
    items = request.data.get('items', [])
    resultados = []
    
    for item in items:
        producto_id = item.get('producto_id')
        proveedor_id = item.get('proveedor_id')
        cantidad = item.get('cantidad', 1)
        
        if not all([producto_id, proveedor_id]):
            continue
            
        calculo = PreciosService.calcular_precio_sugerido(
            proveedor_id, producto_id, cantidad
        )
        
        if calculo:
            resultados.append({
                'producto_id': producto_id,
                'proveedor_id': proveedor_id,
                'cantidad': cantidad,
                **calculo
            })
        else:
            resultados.append({
                'producto_id': producto_id,
                'proveedor_id': proveedor_id,
                'cantidad': cantidad,
                'error': 'No se encontró lista de precios activa'
            })
    
    return Response(resultados)

@api_view(['GET'])
def calcular_precio_sugerido(request):
    """Calcula precio sugerido para un producto específico"""
    producto_id = request.GET.get('producto_id')
    proveedor_id = request.GET.get('proveedor_id')
    cantidad = int(request.GET.get('cantidad', 1))
    
    if not all([producto_id, proveedor_id]):
        return Response(
            {'error': 'Se requieren producto_id y proveedor_id'}, 
            status=status.HTTP_400_BAD_REQUEST
        )
    
    calculo = PreciosService.calcular_precio_sugerido(
        proveedor_id, producto_id, cantidad
    )
    
    if calculo:
        return Response(calculo)
    else:
        return Response(
            {'error': 'No se encontró lista de precios activa'}, 
            status=status.HTTP_404_NOT_FOUND
        )

@api_view(['GET'])
def listas_por_proveedor(request):
    """Obtiene listas de precios por proveedor"""
    proveedor_id = request.GET.get('proveedor_id')
    if not proveedor_id:
        return Response(
            {'error': 'Se requiere proveedor_id'}, 
            status=status.HTTP_400_BAD_REQUEST
        )
    
    listas = ListaPrecioProveedor.objects.filter(
        proveedor_id=proveedor_id, 
        activo=True
    ).select_related('producto')
    
    serializer = ListaPrecioProveedorSerializer(listas, many=True)
    return Response(serializer.data)

@api_view(['POST'])
def desactivar_lista_precio(request, pk):
    """Desactiva una lista de precios"""
    lista_precio = get_object_or_404(ListaPrecioProveedor, id=pk)
    lista_precio.activo = False
    lista_precio.save()
    
    return Response({
        'message': 'Lista de precios desactivada correctamente',
        'lista_id': lista_precio.id
    })

@api_view(['POST'])
def actualizar_listas_masivo(request):
    """Actualización masiva de listas de precios"""
    serializer = ActualizarListaPreciosSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
    proveedor_id = serializer.validated_data['proveedor_id']
    precios_data = serializer.validated_data['precios']
    
    try:
        with transaction.atomic():
            proveedor = Proveedor.objects.get(id=proveedor_id)
            actualizados = 0
            creados = 0
            
            for precio_item in precios_data:
                producto_id = precio_item.get('producto_id')
                precio_base = precio_item.get('precio_base')
                margen_ganancia = precio_item.get('margen_ganancia', 30.0)
                
                producto = Producto.objects.get(id=producto_id)
                
                # Buscar si ya existe una lista activa
                lista_existente = ListaPrecioProveedor.objects.filter(
                    proveedor=proveedor,
                    producto=producto,
                    activo=True
                ).first()
                
                if lista_existente:
                    # Crear registro en historial antes de actualizar
                    HistorialPrecios.objects.create(
                        lista_precio=lista_existente,
                        precio_anterior=lista_existente.precio_base,
                        precio_nuevo=precio_base,
                        margen_anterior=lista_existente.margen_ganancia,
                        margen_nuevo=margen_ganancia,
                        usuario=request.user,
                        motivo=precio_item.get('motivo', 'Actualización masiva')
                    )
                    
                    # Actualizar lista existente
                    lista_existente.precio_base = precio_base
                    lista_existente.margen_ganancia = margen_ganancia
                    lista_existente.save()
                    actualizados += 1
                else:
                    # Crear nueva lista
                    ListaPrecioProveedor.objects.create(
                        proveedor=proveedor,
                        producto=producto,
                        precio_base=precio_base,
                        margen_ganancia=margen_ganancia
                    )
                    creados += 1
            
            return Response({
                'message': f'Listas de precios actualizadas: {actualizados} actualizadas, {creados} nuevas',
                'actualizados': actualizados,
                'creados': creados
            })
            
    except Exception as e:
        return Response(
            {'error': f'Error en actualización masiva: {str(e)}'}, 
            status=status.HTTP_400_BAD_REQUEST
        )

@api_view(['GET'])
@permission_classes([AllowAny])
def dashboard_data(request):
    try:
        from django.db.models import Sum, Count, Q, F
        # ¡Asegurate de importar Pedido acá!
        from .models import Venta, Turno, Producto, DetalleVenta, ConfiguracionSistema, MovimientoCaja, SesionCaja, Pedido
        from datetime import datetime, time, timedelta
        from django.utils import timezone
        
        period = request.GET.get('period', 'semana')
        date_from_str = request.GET.get('date_from')
        date_to_str = request.GET.get('date_to')
        
        ahora_arg = datetime.now(ARG_TZ)
        hoy_date = ahora_arg.date()
        start_date, end_date = None, None

        if date_from_str and date_to_str:
            try:
                d_from = datetime.strptime(date_from_str, '%Y-%m-%d').date()
                d_to = datetime.strptime(date_to_str, '%Y-%m-%d').date()
                start_date = datetime.combine(d_from, time.min).replace(tzinfo=ARG_TZ)
                end_date = datetime.combine(d_to, time.max).replace(tzinfo=ARG_TZ)
            except ValueError: pass

        if not start_date:
            if period == 'hoy':
                start_date = datetime.combine(hoy_date, time.min).replace(tzinfo=ARG_TZ)
                end_date = datetime.combine(hoy_date, time.max).replace(tzinfo=ARG_TZ)
            elif period == 'mes':
                start_date = datetime.combine(hoy_date.replace(day=1), time.min).replace(tzinfo=ARG_TZ)
                end_date = datetime.combine(hoy_date, time.max).replace(tzinfo=ARG_TZ)
            else:
                start_date_d = hoy_date - timedelta(days=6)
                start_date = datetime.combine(start_date_d, time.min).replace(tzinfo=ARG_TZ)
                end_date = datetime.combine(hoy_date, time.max).replace(tzinfo=ARG_TZ)

        # ==========================================
        # 1. MÉTRICAS OPERATIVAS (Para cantidades)
        # ==========================================
        ventas_periodo = Venta.objects.filter(fecha__range=(start_date, end_date), anulada=False)
        turnos_periodo = Turno.objects.filter(fecha__range=(start_date, end_date), estado='COMPLETADO')
        
        servicios_realizados = turnos_periodo.count()
        # Productos vendidos: SOLO ventas no anuladas de tipo PRODUCTO
        # (excluye las ventas documentales tipo TURNO para evitar doble conteo)
        ventas_producto_periodo = ventas_periodo.filter(tipo='PRODUCTO')
        productos_vendidos = DetalleVenta.objects.filter(venta__in=ventas_producto_periodo, producto__isnull=False).aggregate(total=Sum('cantidad'))['total'] or 0

        # ==========================================
        # 2. MÉTRICAS FINANCIERAS (DESDE LA CAJA)
        # ==========================================
        movimientos_ingreso = MovimientoCaja.objects.filter(tipo='INGRESO', fecha__range=(start_date, end_date))
        movimientos_egreso = MovimientoCaja.objects.filter(tipo='EGRESO', fecha__range=(start_date, end_date))

        ingresos_totales = movimientos_ingreso.aggregate(total=Sum('monto'))['total'] or 0
        egresos_totales = movimientos_egreso.aggregate(total=Sum('monto'))['total'] or 0

        # ==========================================
        # 2b. RESULTADO NETO DE CAJA + PERÍODO ANTERIOR EQUIVALENTE
        # ==========================================
        resultado_neto = float(ingresos_totales) - float(egresos_totales)

        # Período anterior con la misma duración, que finaliza el día previo al inicio del actual.
        # Misma fuente (MovimientoCaja) y misma zona horaria (ARG_TZ) que los valores actuales.
        delta_days = (end_date.date() - start_date.date()).days
        prev_end_date = start_date.date() - timedelta(days=1)
        prev_start_date = prev_end_date - timedelta(days=delta_days)
        prev_start = datetime.combine(prev_start_date, time.min).replace(tzinfo=ARG_TZ)
        prev_end = datetime.combine(prev_end_date, time.max).replace(tzinfo=ARG_TZ)

        ingresos_anterior = float(MovimientoCaja.objects.filter(tipo='INGRESO', fecha__range=(prev_start, prev_end)).aggregate(total=Sum('monto'))['total'] or 0)
        egresos_anterior = float(MovimientoCaja.objects.filter(tipo='EGRESO', fecha__range=(prev_start, prev_end)).aggregate(total=Sum('monto'))['total'] or 0)
        resultado_neto_anterior = ingresos_anterior - egresos_anterior

        # Variación porcentual: solo si el período anterior tiene base (evita Infinity/NaN)
        if ingresos_anterior:
            variacion_ingresos = round(((float(ingresos_totales) - ingresos_anterior) / ingresos_anterior) * 100, 1)
        else:
            variacion_ingresos = None

        if resultado_neto_anterior:
            variacion_resultado_neto = round(((resultado_neto - resultado_neto_anterior) / resultado_neto_anterior) * 100, 1)
        else:
            variacion_resultado_neto = None

        # Ingresos agrupados por Medio de Pago
        ingresos_por_medio_query = movimientos_ingreso.values('metodo_pago').annotate(total=Sum('monto')).order_by('-total')
        dict_medios = dict(MovimientoCaja.METODO_CHOICES)
        ingresos_por_medio = [
            {'medio': dict_medios.get(m['metodo_pago'], m['metodo_pago']), 'total': float(m['total'])} 
            for m in ingresos_por_medio_query
        ]

        # ==========================================
        # 3. DATOS DE LA CAJA ACTUAL Y HUÉRFANOS
        # ==========================================
        caja_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).exists()
        pendientes_data = {'cantidad': 0, 'total_dinero': 0}
        
        if not caja_abierta:
            huerfanos = MovimientoCaja.objects.filter(sesion_caja__isnull=True)
            pendientes_data['cantidad'] = huerfanos.count()
            pendientes_data['total_dinero'] = float(huerfanos.aggregate(t=Sum('monto'))['t'] or 0)

        # ==========================================
        # 4. GRÁFICO DIARIO (BASADO EN CAJA)
        # ==========================================
        labels_dias, ventas_por_dia = [], []
        delta_days = (end_date.date() - start_date.date()).days
        for i in range(delta_days + 1):
            curr = start_date.date() + timedelta(days=i)
            l_s = datetime.combine(curr, time.min).replace(tzinfo=ARG_TZ)
            l_e = datetime.combine(curr, time.max).replace(tzinfo=ARG_TZ)
            
            tot = MovimientoCaja.objects.filter(tipo='INGRESO', fecha__range=(l_s, l_e)).aggregate(t=Sum('monto'))['t'] or 0
            labels_dias.append(f"{curr.day}/{curr.month}")
            ventas_por_dia.append(float(tot))

        # ==========================================
        # 5. PEDIDOS EN CAMINO (ALERTA DE PROVEEDORES)
        # ==========================================
        # Buscamos pedidos confirmados que lleguen hoy o en el futuro
        pedidos_proximos_qs = Pedido.objects.filter(
            estado='CONFIRMADO', 
            fecha_esperada_recepcion__isnull=False,
            fecha_esperada_recepcion__gte=hoy_date
        ).select_related('proveedor').order_by('fecha_esperada_recepcion')[:5]

        pedidos_proximos = []
        for p in pedidos_proximos_qs:
            fecha_llegada_date = p.fecha_esperada_recepcion.date() if hasattr(p.fecha_esperada_recepcion, 'date') else p.fecha_esperada_recepcion
            dias_restantes = (fecha_llegada_date - hoy_date).days
            
            pedidos_proximos.append({
                'id': p.id,
                'proveedor': p.proveedor.nombre if p.proveedor else 'Desconocido',
                'fecha_llegada': fecha_llegada_date.strftime('%d/%m/%Y'),
                'dias_restantes': dias_restantes
            })

        # ==========================================
        # 6. COBROS PENDIENTES
        # Fuente única de verdad: Turno.calcular_saldo_pendiente() (mismo método
        # que usa el serializer y el listado de turnos para "FALTA COBRAR").
        # Se incluyen turnos RESERVADO y COMPLETADO; se excluyen CANCELADO
        # (no son cobranza futura) y reembolsos COMPLETADO (dinero ya devuelto).
        # Orden cronológico (fecha + hora) para el detalle compacto.
        # ==========================================
        turnos_con_saldo = [
            t for t in Turno.objects.filter(
                estado__in=['RESERVADO', 'COMPLETADO'],
                reembolso_estado__in=['NO_APLICA', 'PENDIENTE'],
            ).select_related('cliente').order_by('fecha', 'hora')
            if t.calcular_saldo_pendiente() > 0
        ]
        cobros_pendientes = {
            'total': round(sum(float(t.calcular_saldo_pendiente()) for t in turnos_con_saldo), 2),
            'turnos': len(turnos_con_saldo),
            # Detalle compacto: primeros 5 pendientes en orden cronológico
            'detalle': [
                {
                    'id': t.id,
                    'fecha': t.fecha.strftime('%d/%m/%Y'),
                    'hora': t.hora.strftime('%H:%M'),
                    'cliente': f"{t.cliente.nombre} {t.cliente.apellido}".strip() if t.cliente else 'Sin asignar',
                    'saldo': float(t.calcular_saldo_pendiente()),
                }
                for t in turnos_con_saldo[:5]
            ],
        }

        # ==========================================
        # 7. PRÓXIMOS TURNOS (agenda compacta)
        # Los primeros 5 turnos futuros en orden cronológico (fecha + hora ASC).
        # Solo RESERVADO (aún por ocurrir); quedan excluidos CANCELADO, COMPLETADO
        # (ya atendidos) y las fechas pasadas.
        # ==========================================
        proximos_turnos_qs = Turno.objects.filter(
            fecha__gte=hoy_date,
            estado='RESERVADO',
        ).select_related('cliente', 'peluquero').prefetch_related('servicios').order_by('fecha', 'hora')[:5]

        proximos_turnos = []
        for t in proximos_turnos_qs:
            servicios_str = ', '.join(s.nombre for s in t.servicios.all())
            cliente_nombre = f"{t.cliente.nombre} {t.cliente.apellido}".strip() if t.cliente else 'Sin asignar'
            proximos_turnos.append({
                'id': t.id,
                'fecha': t.fecha.strftime('%d/%m/%Y'),
                'fecha_iso': t.fecha.isoformat(),
                'hora': t.hora.strftime('%H:%M'),
                'cliente': cliente_nombre,
                'servicios': servicios_str,
                'estado': t.estado,
            })

        # Info de la empresa
        config = ConfiguracionSistema.get_solo()
        if request.user.is_authenticated:
            usuario_emisor = f"{request.user.nombre} {request.user.apellido}".strip() or request.user.username
        else:
            usuario_emisor = "Anónimo"

        return Response({
            'ingresosTotales': float(ingresos_totales),
            'egresosTotales': float(egresos_totales), 
            'resultadoNeto': resultado_neto,
            'resultadoNetoAnterior': resultado_neto_anterior,
            'ingresosAnteriores': ingresos_anterior,
            'egresosAnteriores': egresos_anterior,
            'variacionIngresos': variacion_ingresos,
            'variacionResultadoNeto': variacion_resultado_neto,
            'periodoAnterior': f"{prev_start_date.strftime('%d/%m/%Y')} al {prev_end_date.strftime('%d/%m/%Y')}",
            'serviciosRealizados': servicios_realizados,
            'productosVendidos': productos_vendidos,
            'ventasPorDia': ventas_por_dia,
            'labelsDias': labels_dias,
            'ingresosPorMedio': ingresos_por_medio,
            'usuario_emisor': usuario_emisor,
            'cajaAbierta': caja_abierta,       
            'pendientesInfo': pendientes_data, 
            'pedidosProximos': pedidos_proximos, 
            'cobrosPendientes': cobros_pendientes,
            'proximosTurnos': proximos_turnos,
            'empresa': {
                'razon_social': config.razon_social,
                'cuil_cuit': config.cuil_cuit,
                'direccion': config.direccion,
                'telefono': config.telefono,
                'email': config.email
            }
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return Response({'error': str(e)}, status=500)

# ================================
# CONFIGURACIÓN REOFERTA AUTOMÁTICA
# ================================

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def obtener_configuracion_reoferta(request):
    """Obtiene la configuración actual del módulo de reoferta"""
    try:
        from .models import ConfiguracionReoferta
        config = ConfiguracionReoferta.get_configuracion()
        
        return Response({
            'id': config.id,
            'descuento_por_defecto': float(config.descuento_por_defecto),
            'tiempo_limite_respuesta': config.tiempo_limite_respuesta,
            'max_intentos_notificacion': config.max_intentos_notificacion,
            'activo': config.activo,
            'notificar_email': config.notificar_email,
            'notificar_whatsapp': config.notificar_whatsapp,
            'fecha_actualizacion': config.fecha_actualizacion
        })
        
    except Exception as e:
        return Response({'error': str(e)}, status=500)

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def actualizar_configuracion_reoferta(request):
    """Actualiza la configuración del módulo de reoferta"""
    try:
        from .models import ConfiguracionReoferta
        
        config = ConfiguracionReoferta.get_configuracion()
        
        # Actualizar campos
        if 'descuento_por_defecto' in request.data:
            config.descuento_por_defecto = request.data['descuento_por_defecto']
        if 'tiempo_limite_respuesta' in request.data:
            config.tiempo_limite_respuesta = request.data['tiempo_limite_respuesta']
        if 'max_intentos_notificacion' in request.data:
            config.max_intentos_notificacion = request.data['max_intentos_notificacion']
        if 'activo' in request.data:
            config.activo = request.data['activo']
        if 'notificar_email' in request.data:
            config.notificar_email = request.data['notificar_email']
        if 'notificar_whatsapp' in request.data:
            config.notificar_whatsapp = request.data['notificar_whatsapp']
        
        config.save()
        
        return Response({
            'message': 'Configuración actualizada correctamente',
            'configuracion': {
                'id': config.id,
                'descuento_por_defecto': float(config.descuento_por_defecto),
                'tiempo_limite_respuesta': config.tiempo_limite_respuesta,
                'activo': config.activo
            }
        })
        
    except Exception as e:
        return Response({'error': str(e)}, status=500)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def estadisticas_reoferta(request):
    """Obtiene estadísticas del módulo de reoferta"""
    try:
        from .models import InteresTurnoLiberado
        from django.db.models import Count, Q
        from datetime import datetime, timedelta
        
        # Estadísticas generales
        total_interesados = InteresTurnoLiberado.objects.count()
        total_ofertas_enviadas = InteresTurnoLiberado.objects.filter(oferta_enviada=True).count()
        total_ofertas_aceptadas = InteresTurnoLiberado.objects.filter(oferta_aceptada=True).count()
        
        # Tasa de conversión
        tasa_conversion = 0
        if total_ofertas_enviadas > 0:
            tasa_conversion = (total_ofertas_aceptadas / total_ofertas_enviadas) * 100
        
        # Estadísticas del último mes
        ultimo_mes = datetime.now() - timedelta(days=30)
        ofertas_ultimo_mes = InteresTurnoLiberado.objects.filter(
            fecha_oferta_enviada__gte=ultimo_mes
        ).count()
        
        aceptadas_ultimo_mes = InteresTurnoLiberado.objects.filter(
            fecha_respuesta__gte=ultimo_mes,
            oferta_aceptada=True
        ).count()
        
        return Response({
            'estadisticas_generales': {
                'total_interesados': total_interesados,
                'total_ofertas_enviadas': total_ofertas_enviadas,
                'total_ofertas_aceptadas': total_ofertas_aceptadas,
                'tasa_conversion': round(tasa_conversion, 2),
                'ofertas_ultimo_mes': ofertas_ultimo_mes,
                'aceptadas_ultimo_mes': aceptadas_ultimo_mes
            }
        })
        
    except Exception as e:
        return Response({'error': str(e)}, status=500)

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def forzar_reoferta(request, turno_id):
    """Fuerza el proceso de reoferta para un turno específico"""
    try:
        from .turno_service import TurnoService
        
        resultado = TurnoService.procesar_reoferta_automatica(turno_id)
        
        return Response({
            'success': resultado,
            'message': 'Proceso de reoferta ejecutado correctamente' if resultado else 'No se pudo ejecutar la reoferta'
        })
        
    except Exception as e:
        return Response({'error': str(e)}, status=500)

@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])
def procesar_respuesta_oferta(request, interes_id):
    """Webhook para procesar respuestas de clientes a ofertas de reoferta"""
    try:
        from .models import InteresTurnoLiberado, Turno
        from django.utils import timezone
        
        interes = get_object_or_404(InteresTurnoLiberado, id=interes_id)
        accion = request.data.get('accion')  # 'aceptar' o 'rechazar'
        
        if accion == 'aceptar':
            # Marcar como aceptada
            interes.aceptar_oferta()
            
            # Buscar turno cancelado relacionado
            turno_cancelado = Turno.objects.filter(
                fecha=interes.fecha_deseada,
                hora=interes.hora_deseada,
                peluquero=interes.peluquero,
                estado='CANCELADO'
            ).first()
            
            if turno_cancelado:
                # Crear nuevo turno para el cliente
                nuevo_turno = Turno.objects.create(
                    fecha=interes.fecha_deseada,
                    hora=interes.hora_deseada,
                    estado='RESERVADO',
                    canal='WEB',
                    tipo_pago='PENDIENTE',
                    medio_pago='PENDIENTE',
                    monto_seña=0,
                    monto_total=interes.servicio.precio * (1 - interes.descuento_aplicado / 100),
                    cliente=interes.cliente,
                    peluquero=interes.peluquero
                )
                nuevo_turno.servicios.add(interes.servicio)
                
                return Response({
                    'success': True,
                    'message': 'Oferta aceptada. Turno reservado exitosamente.',
                    'turno_id': nuevo_turno.id
                })
            else:
                return Response({
                    'success': False,
                    'message': 'No se encontró el turno cancelado relacionado.'
                }, status=400)
                
        elif accion == 'rechazar':
            interes.rechazar_oferta()
            return Response({
                'success': True,
                'message': 'Oferta rechazada.'
            })
        else:
            return Response({
                'success': False,
                'message': 'Acción no válida. Use "aceptar" o "rechazar".'
            }, status=400)
            
    except Exception as e:
        return Response({
            'success': False,
            'message': f'Error procesando respuesta: {str(e)}'
        }, status=500)


# EN usuarios/views.py

@api_view(["GET"])
@permission_classes([AllowAny])
def listar_marcas(request):
    """
    Devuelve las marcas con la lista de nombres de sus proveedores.
    """
    marcas = Marca.objects.all().annotate(
        productos_count=models.Count("productos"),
        total_proveedores=models.Count("proveedores"),
    ).order_by('nombre')

    data = []
    for marca in marcas:
        # 🔥 CLAVE: Esto manda una lista de strings ["Loreal", "Sedal"]
        proveedores_nombres = list(marca.proveedores.values_list("nombre", flat=True))

        data.append({
            "id": marca.id,
            "nombre": marca.nombre,
            "descripcion": marca.descripcion,
            "estado": marca.estado,
            "estado_display": marca.get_estado_display(),
            "productos_count": marca.productos_count,
            "total_proveedores": marca.total_proveedores,
            "proveedores_nombres": proveedores_nombres, 
            "fecha_creacion": marca.fecha_creacion,
        })

    return Response(data)

@api_view(['POST'])
@permission_classes([AllowAny])
def crear_marca(request):
    """Crea marca y asocia proveedores"""
    try:
        data = request.data
        nombre = data.get('nombre')
        
        if not nombre:
            return Response({'message': 'El nombre es obligatorio'}, status=400)
            
        if Marca.objects.filter(nombre__iexact=nombre).exists():
            return Response({'message': 'La marca ya existe'}, status=400)
            
        marca = Marca.objects.create(
            nombre=nombre,
            descripcion=data.get('descripcion', ''),
            estado=data.get('estado', 'activo')
        )
        
        # Guardar proveedores si vienen
        if 'proveedores' in data and isinstance(data['proveedores'], list):
            marca.proveedores.set(data['proveedores'])
            
        return Response({'id': marca.id, 'nombre': marca.nombre}, status=201)
    except Exception as e:
        return Response({'message': str(e)}, status=400)

# En usuarios/views.py

@api_view(['GET', 'PUT'])
@permission_classes([AllowAny])
def actualizar_marca(request, pk):
    marca = get_object_or_404(Marca, pk=pk)

    if request.method == 'GET':
        # Recuperamos los IDs de forma segura
        ids_proveedores = list(marca.proveedores.values_list('id', flat=True))
        
        return Response({
            'id': marca.id,
            'nombre': marca.nombre,
            'descripcion': marca.descripcion or '', # Si es Null, manda cadena vacía
            'estado': marca.estado,
            'proveedores': ids_proveedores
        })

    if request.method == 'PUT':
        try:
            data = request.data
            
            # Actualizamos campos básicos
            marca.nombre = data.get('nombre', marca.nombre)
            marca.descripcion = data.get('descripcion', marca.descripcion)
            marca.estado = data.get('estado', marca.estado)
            
            proveedores_data = data.get('proveedores')
            
            if proveedores_data is not None and isinstance(proveedores_data, list):
                ids_limpios = [id for id in proveedores_data if id]
                marca.proveedores.set(ids_limpios)
            elif proveedores_data == []: 
                marca.proveedores.clear()
            
            marca.save()
            return Response({'status': 'ok', 'message': 'Marca actualizada correctamente'})
            
        except Exception as e:
            print(f"❌ Error al actualizar marca {pk}: {str(e)}") # Log para ver en terminal
            return Response({'error': f'Error interno: {str(e)}'}, status=400)

@csrf_exempt
def cambiar_estado_marca(request, pk):
    """Cambia el estado de una marca (activo/inactivo)"""
    if request.method != 'PATCH':
        return JsonResponse({'error': 'Método no permitido'}, status=405)
    
    try:
        marca = get_object_or_404(Marca, pk=pk)
        data = json.loads(request.body)
        nuevo_estado = data.get('estado')
        
        if nuevo_estado not in ['activo', 'inactivo']:
            return JsonResponse({'error': 'Estado inválido'}, status=400)
        
        marca.estado = nuevo_estado
        marca.save()
        
        return JsonResponse({
            'status': 'ok',
            'message': f'Estado cambiado a {nuevo_estado}',
            'marca': {
                'id': marca.id,
                'nombre': marca.nombre,
                'estado': marca.estado
            }
        })
        
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)


class MarcaSerializer(serializers.ModelSerializer):
    estado_display = serializers.CharField(source="get_estado_display", read_only=True)
    productos_count = serializers.IntegerField(read_only=True)
    total_proveedores = serializers.IntegerField(read_only=True)
    proveedores_nombres = serializers.ListField(child=serializers.CharField(), read_only=True)

    class Meta:
        model = Marca
        fields = [
            "id",
            "nombre",
            "descripcion",
            "estado",
            "estado_display",
            "productos_count",
            "total_proveedores",
            "proveedores_nombres",
            "fecha_creacion",
        ]
    

@csrf_exempt
def eliminar_marca(request, pk):
    """Elimina una marca (si no tiene productos asociados)"""
    if request.method != 'DELETE':
        return JsonResponse({'error': 'Método no permitido'}, status=405)
    
    try:
        marca = get_object_or_404(Marca, pk=pk)
        
        # Verificar si tiene productos asociados
        productos_count = Producto.objects.filter(marca=marca).count()
        if productos_count > 0:
            return JsonResponse({
                'error': f'No se puede eliminar la marca porque tiene {productos_count} producto(s) asociado(s)',
                'suggestion': 'Cambie el estado a "inactivo" en su lugar.'
            }, status=400)
        
        marca.delete()
        return JsonResponse({
            'status': 'ok',
            'message': 'Marca eliminada correctamente'
        })
        
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def cancelar_turno_unificado(request, turno_id):
    """✅ VERSIÓN NUEVA - Usa TurnoService SIN Celery"""
    try:
        print(f"🔄 CANCELANDO TURNO {turno_id} - VISTA NUEVA")
        
        # Obtener datos del request
        motivo = request.data.get('motivo_cancelacion', 'Cancelado por el cliente')
        observacion = request.data.get('obs_cancelacion', '')

        # Estado anterior (para ANTES -> DESPUÉS reales en la auditoría)
        try:
            from usuarios.models import Turno as TurnoModel
            estado_anterior = TurnoModel.objects.filter(id=turno_id).values_list('estado', flat=True).first() or 'DESCONOCIDO'
        except Exception:
            estado_anterior = 'DESCONOCIDO'
        
        # Llamar al NUEVO TurnoService
        from usuarios.turno_service import TurnoService
        
        success, message = TurnoService.procesar_cancelacion_automatica(
            turno_id, 
            usuario_cancelacion=request.user,
            motivo=motivo,
            observacion=observacion
        )
        
        if not success:
            return Response({'error': message}, status=400)
        
        # 🏦 Alias para devolución informado por el cliente web: se persiste en
        # Turno.reembolso_alias (campo existente) y Gestión de Reintegro lo precarga.
        reembolso_alias = str(request.data.get('reembolso_alias') or '').strip()[:100] or None
        if reembolso_alias:
            from usuarios.models import Turno
            Turno.objects.filter(id=turno_id).update(reembolso_alias=reembolso_alias)
        
        # Auditoría
        from usuarios.models import Notificacion
        try:
            from .auditoria_service import AuditoriaService
            AuditoriaService.registrar(
                accion='CANCELAR',
                modelo_afectado='Turno',
                objeto_id=turno_id,
                detalles={
                    'estado': {'tipo': 'CAMBIO', 'anterior': estado_anterior, 'nuevo': 'CANCELADO'}
                },
                mensaje=motivo,
                usuario=request.user,
                contexto={
                    'operacion': 'cancelar_turno_unificado',
                    'motivo': motivo,
                    'observacion': observacion,
                },
            )
            
            # 🔥 DISPARADOR DE NOTIFICACIÓN AGREGADO AQUÍ 🔥
            Notificacion.objects.create(
                tipo='TURNO',
                mensaje=f'Turno cancelado: {request.user.nombre} canceló un turno.',
                link='/turnos'
            )
            
        except Exception as e:
            print(f"⚠️ Error en auditoría: {e}")
        
        return Response({
            'status': 'ok', 
            'message': message
        })
        
    except Exception as e:
        print(f"❌ Error en cancelar_turno_unificado: {str(e)}")
        return Response({'error': f'Error interno: {str(e)}'}, status=500)
    
@api_view(['GET'])
@authentication_classes([])
@permission_classes([AllowAny])
def obtener_info_oferta(request, turno_id, token):
    """
    ✅ Llama al Service restaurado para mostrar MULTI-SERVICIO y Saldos.
    Incluye campo 'autenticado' para que el frontend no dependa de localStorage.
    """
    try:
        from .turno_service import ReofertaAutomaticaService
        
        data, error = ReofertaAutomaticaService.obtener_datos_oferta_previa(turno_id, token)
        
        if error:
            return Response({'error': error}, status=400)

        from rest_framework.authentication import TokenAuthentication, SessionAuthentication
        autenticado = False
        for auth_class in [TokenAuthentication, SessionAuthentication]:
            try:
                result = auth_class().authenticate(request)
                if result is not None:
                    autenticado = True
                    break
            except Exception:
                continue

        data['autenticado'] = autenticado
        return Response(data)
    except Exception as e:
        return Response({'error': str(e)}, status=500)
    
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def listar_intereses_usuario(request):
    """
    Lista intereses del usuario autenticado
    """
    try:
        intereses = InteresTurnoLiberado.objects.filter(
            cliente=request.user
        ).select_related('servicio', 'peluquero').order_by('-fecha_registro')
        
        data = []
        for interes in intereses:
            data.append({
                'id': interes.id,
                'servicio_nombre': interes.servicio.nombre,
                'peluquero_nombre': f"{interes.peluquero.nombre} {interes.peluquero.apellido}",
                'fecha_deseada': interes.fecha_deseada.strftime('%d/%m/%Y'),
                'hora_deseada': interes.hora_deseada.strftime('%H:%M'),
                'fecha_registro': interes.fecha_registro.strftime('%d/%m/%Y %H:%M'),
                'estado_oferta': interes.estado_oferta,
                'descuento_aplicado': float(interes.descuento_aplicado)
            })
        
        return Response(data)
        
    except Exception as e:
        logger.error(f"Error listando intereses: {str(e)}")
        return Response({
            'error': 'Error al cargar los intereses'
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

@api_view(['DELETE'])
@permission_classes([IsAuthenticated])
def eliminar_interes_turno(request, interes_id):
    """
    Elimina un interés en turnos
    """
    try:
        interes = InteresTurnoLiberado.objects.get(id=interes_id, cliente=request.user)
        interes.delete()
        
        return Response({
            'success': True,
            'message': 'Interés eliminado correctamente'
        })
        
    except InteresTurnoLiberado.DoesNotExist:
        return Response({
            'error': 'Interés no encontrado'
        }, status=status.HTTP_404_NOT_FOUND)
    except Exception as e:
        logger.error(f"Error eliminando interés: {str(e)}")
        return Response({
            'error': 'Error al eliminar el interés'
        }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

# Función auxiliar para obtener IP del cliente
def get_client_ip(request):
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0]
    else:
        ip = request.META.get('REMOTE_ADDR')
    return ip


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def completar_reembolso_manual(request, turno_id):
    """Marca un reembolso como completado (devolución manual) y registra EGRESOS"""
    from .models import SesionCaja, Turno, MovimientoCaja, Auditoria

    sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
    if not sesion_abierta:
        return Response(
            {"error": "Debe abrir una caja diaria antes de registrar la devolución de dinero."}, 
            status=status.HTTP_400_BAD_REQUEST
        )
    try:
        with transaction.atomic():
            turno = Turno.objects.select_for_update().get(id=turno_id)

            if turno.reembolso_estado != 'PENDIENTE':
                return Response({'error': 'El reembolso no está pendiente'}, status=400)

            # Calcular total a devolver
            if turno.tipo_pago == 'TOTAL' or turno.medio_pago_restante:
                monto_total_devolucion = float(turno.monto_total)
            else:
                monto_total_devolucion = float(turno.monto_seña if turno.monto_seña else turno.monto_total)

            # Validar que no se devuelva más de lo que realmente ingresó a caja
            from django.db.models import Sum
            total_ingresos = MovimientoCaja.objects.filter(
                turno_relacionado=turno, tipo='INGRESO'
            ).aggregate(total=Sum('monto'))['total'] or 0
            total_egresos = MovimientoCaja.objects.filter(
                turno_relacionado=turno, tipo='EGRESO'
            ).aggregate(total=Sum('monto'))['total'] or 0
            disponible = float(total_ingresos - total_egresos)

            if monto_total_devolucion > disponible + 0.01:
                return Response({
                    'error': f'El monto a devolver (${monto_total_devolucion:.2f}) supera lo disponible para este turno (${disponible:.2f}).'
                }, status=400)

            # Montos reales a devolver por cada medio: libres, el medio original
            # SOLO sugiere/precarga y nunca restringe el medio de devolución.
            monto_efectivo = float(request.data.get('monto_efectivo', 0))
            monto_mp = float(request.data.get('monto_mp', 0))

            if monto_efectivo < 0 or monto_mp < 0:
                return Response({'error': 'Los montos no pueden ser negativos.'}, status=400)

            suma_devuelta = monto_efectivo + monto_mp
            if abs(suma_devuelta - monto_total_devolucion) > 0.01:
                return Response({'error': 'La suma no coincide con el total a reembolsar'}, status=400)

            # La devolución por Mercado Pago es SIEMPRE manual (fuera de HairSoft).
            # El sistema solo registra la operación y, si el administrador lo indica,
            # el Alias de destino de la transferencia. Nunca se ejecuta refund por API.
            if monto_mp > 0:
                turno.reembolso_alias = str(request.data.get('reembolso_alias', '') or '').strip()[:100] or None

            # Marcar como COMPLETADO solo cuando el circuito completo tuvo éxito
            # (devolución manual realizada y registrada).
            turno.reembolso_estado = 'COMPLETADO'
            turno.reembolsado = True
            turno._disable_audit = True
            turno.full_clean()
            turno.save()

            # Movimiento de Caja - Efectivo (solo el monto realmente devuelto en efectivo)
            if monto_efectivo > 0:
                MovimientoCaja.objects.create(
                    sesion_caja=sesion_abierta, tipo='EGRESO', metodo_pago='EFECTIVO', concepto='OTROS', 
                    monto=monto_efectivo, turno_relacionado=turno,
                    descripcion=f"Reembolso Cancelación (Efectivo) - Turno #{turno.id}"
                )

            # Movimiento de Caja - MP (solo el monto realmente devuelto por MP)
            if monto_mp > 0:
                id_info = f" (Alias: {turno.reembolso_alias})" if turno.reembolso_alias else ""
                descripcion_mp = f"Reembolso Cancelación (MP Manual) - Turno #{turno.id}{id_info}"
                MovimientoCaja.objects.create(
                    sesion_caja=sesion_abierta, tipo='EGRESO', metodo_pago='MERCADO_PAGO', concepto='OTROS', 
                    monto=monto_mp, turno_relacionado=turno, descripcion=descripcion_mp
                )

            if monto_mp > 0 and monto_efectivo == 0:
                tipo_reembolso = 'DEVOLUCION_MP_MANUAL'
            elif monto_efectivo > 0 and monto_mp == 0:
                tipo_reembolso = 'DEVOLUCION_EFECTIVO'
            else:
                tipo_reembolso = 'DEVOLUCION_MIXTA'

            detalles_auditoria = {
                'reembolso': {'tipo': 'VALOR', 'valor': tipo_reembolso},
                'monto_efectivo': {'tipo': 'VALOR', 'valor': monto_efectivo},
                'monto_mp': {'tipo': 'VALOR', 'valor': monto_mp},
            }

            from .auditoria_service import AuditoriaService
            AuditoriaService.registrar(
                accion='EDITAR',
                modelo_afectado='Turno',
                objeto_id=turno.id,
                detalles=detalles_auditoria,
                mensaje=f'Reembolso manual procesado ({tipo_reembolso})',
                usuario=request.user,
                contexto={
                    'operacion': 'completar_reembolso_manual',
                    'tipo_reembolso': tipo_reembolso,
                    'monto_efectivo': monto_efectivo,
                    'monto_mp': monto_mp,
                    'reembolso_alias': getattr(turno, 'reembolso_alias', '') or '',
                },
            )

            return Response({'status': 'ok', 'message': 'Reembolso procesado correctamente.'})

    except Turno.DoesNotExist:
        return Response({'error': 'Turno no encontrado'}, status=404)
    except Exception as e:
        return Response({'error': str(e)}, status=500)
    
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def aceptar_oferta_turno(request, turno_id, token):
    """
    🔥 VISTA DE CANJE BLINDADA (DEBUG MODE)
    """
    try:
        from usuarios.turno_service import ReofertaAutomaticaService
        from usuarios.models import Turno, InteresTurnoLiberado
        
        cliente = request.user
        logger.info(f"👉 INTENTO DE CANJE: Cliente {cliente.nombre} (ID {cliente.id})")
        
        # Buscar turno
        try:
            turno_liberado = Turno.objects.get(id=turno_id)
        except Turno.DoesNotExist:
            return Response({'error': 'Turno no encontrado'}, status=404)
        
        # Validar token
        if str(turno_liberado.token_reoferta) != str(token):
            logger.error(f"❌ Token inválido. Esperado: {turno_liberado.token_reoferta}, Recibido: {token}")
            return Response({'error': 'Token inválido'}, status=400)
        
        # Buscar interés
        interesado = InteresTurnoLiberado.objects.filter(
            peluquero=turno_liberado.peluquero,
            fecha_deseada=turno_liberado.fecha,
            hora_deseada=turno_liberado.hora,
            cliente=cliente,
            oferta_aceptada=False 
        ).first()

        if not interesado:
            logger.error(f"❌ No se encontró interés activo para Cliente {cliente.id}")
            return Response({'error': 'No tenés una solicitud de espera válida'}, status=400)
        
        # Ejecutar canje
        success, result, saldo_a_favor = ReofertaAutomaticaService.ejecutar_canje(interesado, turno_liberado)
        
        if success:
            logger.info(f"🎉 CANJE EXITOSO.")
            return Response({
                'success': True,
                'message': 'Turno canjeado con éxito',
                'saldo_a_favor': float(saldo_a_favor or 0),
            })
        else:
            logger.error(f"❌ Falló canje: {result}")
            return Response({'error': result}, status=400)
            
    except Exception as e:
        logger.error(f"❌ EXCEPCION: {str(e)}", exc_info=True)
        return Response({'error': f'Error interno: {str(e)}'}, status=500)
    
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def contar_interesados(request, turno_id):
    """
    Cuenta interesados con lógica flexible de hora para coincidir con la tarea de reoferta.
    """
    try:
        turno = get_object_or_404(Turno, pk=turno_id)
        
        # 1. Filtramos por Fecha, Peluquero y Estado (lo básico)
        candidatos = InteresTurnoLiberado.objects.filter(
            fecha_deseada=turno.fecha,
            peluquero=turno.peluquero,
            estado_oferta='pendiente'
        )

        # 2. Filtramos la hora manualmente ignorando los segundos
        # Esto arregla el problema de "10:00:00" vs "10:00"
        cantidad_real = 0
        for c in candidatos:
            if c.hora_deseada.hour == turno.hora.hour and c.hora_deseada.minute == turno.hora.minute:
                cantidad_real += 1

        return Response({'cantidad': cantidad_real})

    except Exception as e:
        print(f"Error contando interesados: {e}")
        return Response({'cantidad': 0})
    
@api_view(['GET', 'POST'])
@permission_classes([AllowAny])
def gestionar_cotizacion_externa(request, token):
    # --- DEBUG ---
    print(f"\n--- 🛰️ PETICIÓN RECIBIDA: {request.method} ---")
    print(f"🔑 TOKEN: {token}")

    # Buscamos la cotización
    cotizacion = get_object_or_404(Cotizacion, token=token)
    
    try:
        producto_nombre = cotizacion.solicitud.producto.nombre
        print(f"📦 PRODUCTO: {producto_nombre} | ID: {cotizacion.id}")
    except AttributeError:
        producto_nombre = "Producto desconocido"
        print("⚠️ ERROR: Esta cotización no tiene una solicitud o producto asociado.")

    if request.method == 'GET':
        if cotizacion.respondio:
            return Response({"ya_respondido": True})
        
        serializer = CotizacionExternaSerializer(cotizacion)
        return Response(serializer.data)

    if request.method == 'POST':
        if cotizacion.respondio:
            return Response({"error": "Esta cotización ya fue completada."}, status=400)
        
        try:
            # Capturamos datos
            cantidad = request.data.get('cantidad', 0)
            precio = request.data.get('precio_ofrecido', 0)
            dias = request.data.get('dias_entrega', 0)
            comentarios = request.data.get('comentarios', '')

            # 🚨 VALIDACIÓN DE NEGOCIO: Prohibir 0 o negativos 🚨
            if int(cantidad) <= 0:
                return Response({
                    "error": f"La cantidad para {producto_nombre} debe ser mayor a 0."
                }, status=400)
            
            if float(precio) <= 0:
                return Response({
                    "error": "El precio ofrecido debe ser mayor a 0."
                }, status=400)

            print(f"💾 PROCESANDO POST: Cant={cantidad}, Precio={precio}, Días={dias}")

            # Guardado en base de datos
            cotizacion.cantidad_ofertada = int(cantidad)
            cotizacion.precio_ofrecido = float(precio)
            cotizacion.dias_entrega = int(dias)
            cotizacion.comentarios = comentarios
            
            cotizacion.respondio = True
            cotizacion.fecha_respuesta = timezone.now()
            cotizacion.save()
            
            print(f"✅ COTIZACIÓN #{cotizacion.id} GUARDADA EXITOSAMENTE")
            
            # 🔥 DISPARADOR DE NOTIFICACIÓN: PROVEEDOR COTIZÓ 🔥
            from usuarios.models import Notificacion
            Notificacion.objects.create(
                tipo='PROVEEDOR',
                mensaje=f'El proveedor {cotizacion.proveedor.nombre} envió presupuesto para {producto_nombre}.',
                link='/proveedores/evaluacion'
            )
            
            return Response({"mensaje": "Éxito", "status": "OK"}, status=200)
            
        except (ValueError, TypeError) as e:
            print(f"❌ ERROR EN DATOS RECIBIDOS: {e}")
            return Response({"error": "Los datos enviados no tienen el formato correcto"}, status=400)

@api_view(['POST'])
@permission_classes([IsAuthenticated])
def rechazar_cotizacion(request, cotizacion_id):
    """Marca una cotización como rechazada por el admin."""
    from usuarios.models import Cotizacion
    try:
        cot = Cotizacion.objects.get(id=cotizacion_id)
    except Cotizacion.DoesNotExist:
        return Response({'error': 'Cotización no encontrada'}, status=404)
    
    if cot.rechazada:
        return Response({'error': 'La cotización ya fue rechazada'}, status=400)
    if cot.es_la_mejor:
        return Response({'error': 'No se puede rechazar una cotización ya adjudicada'}, status=400)
    
    cot.rechazada = True
    cot.save(update_fields=['rechazada'])
    
    # Enviar email al proveedor
    from usuarios.tasks import enviar_email_cotizacion_rechazada
    enviar_email_cotizacion_rechazada.delay(cot.id)
    
    return Response({'status': 'ok', 'mensaje': f'Cotización de {cot.proveedor.nombre} rechazada'})

class SolicitudPresupuestoViewSet(viewsets.ReadOnlyModelViewSet):
    """
    API para que el Gerente vea y gestione las licitaciones de stock.
    """
    queryset = SolicitudPresupuesto.objects.all().order_by('-fecha_creacion')
    serializer_class = SolicitudPresupuestoSerializer
    
    def get_queryset(self):
        # Filtramos para no mostrar las que ya están archivadas
        return SolicitudPresupuesto.objects.exclude(estado='CERRADA_ARCHIVADA')

    @action(detail=True, methods=['post'], url_path='generar-orden')
    @transaction.atomic
    def generar_orden_compra(self, request, pk=None):
        """
        Acción: El Gerente elige una cotización ganadora -> Se crea el Pedido (Orden de Compra) y se notifica al proveedor.
        """
        solicitud = self.get_object()
        cotizacion_id = request.data.get('cotizacion_id')
        
        if not cotizacion_id:
            return Response({"error": "Debe proporcionar el ID de la cotización ganadora."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            cotizacion_ganadora = Cotizacion.objects.get(
                id=cotizacion_id, 
                solicitud=solicitud, 
                respondio=True
            )
        except Cotizacion.DoesNotExist:
            return Response({"error": "Cotización no válida."}, status=status.HTTP_400_BAD_REQUEST)

        if solicitud.estado == 'CERRADA':
            return Response({"error": "Esta solicitud ya tiene un pedido generado."}, status=status.HTTP_400_BAD_REQUEST)

        # 2. DETERMINAR LA CANTIDAD REAL DE LA OFERTA
        cantidad_final = cotizacion_ganadora.cantidad_ofertada 

        # 3. CÁLCULO DE FECHA ESPERADA
        dias_entrega = cotizacion_ganadora.dias_entrega or 0
        fecha_entrega_estimada = timezone.now().date() + timedelta(days=dias_entrega)

        # 4. Crear el PEDIDO DE COMPRA
        nuevo_pedido = Pedido.objects.create(
            proveedor=cotizacion_ganadora.proveedor,
            usuario_creador=request.user if request.user.is_authenticated else None, 
            estado='CONFIRMADO', 
            total=cotizacion_ganadora.precio_ofrecido, 
            fecha_esperada_recepcion=fecha_entrega_estimada,
            observaciones=f"Generado desde Solicitud #{solicitud.id}. Oferta ganadora por {cantidad_final} unidades."
        )

        # 5. CÁLCULO DEL PRECIO UNITARIO REAL
        try:
            precio_unitario_real = cotizacion_ganadora.precio_ofrecido / cantidad_final
        except (ZeroDivisionError, TypeError):
            precio_unitario_real = 0

        # 6. CREAR EL DETALLE
        DetallePedido.objects.create(
            pedido=nuevo_pedido,
            producto=solicitud.producto,
            cantidad=cantidad_final,
            precio_unitario=precio_unitario_real,
            cantidad_recibida=0
        )

        # 7. Actualizar estados de la Licitación
        solicitud.estado = 'CERRADA'
        solicitud.pedido_generado = nuevo_pedido
        solicitud.save()

        # Marcar la cotización como la ganadora
        cotizacion_ganadora.es_la_mejor = True
        cotizacion_ganadora.save()

        # 🔥 8. EL DISPARADOR DEL CORREO DE APROBACIÓN
        try:
            from usuarios.tasks import enviar_email_pedido_confirmado
            from django.db import transaction
            
            # Usamos on_commit para asegurar que el pedido ya existe en la DB antes de que Celery lo busque
            transaction.on_commit(lambda: enviar_email_pedido_confirmado.delay(nuevo_pedido.id))
            print(f"🚀 Tarea de email enviada a Celery para el nuevo pedido {nuevo_pedido.id}")
            
        except Exception as celery_err:
            print(f"⚠️ Error al llamar a Celery: {celery_err}")

        return Response({
            "mensaje": f"¡Orden de Compra #{nuevo_pedido.id} generada por {cantidad_final} unidades!",
            "pedido_id": nuevo_pedido.id
        }, status=status.HTTP_201_CREATED)

@api_view(['GET'])
@permission_classes([AllowAny])
def validar_cupon(request, codigo):
    """Valida si un cupón existe, está vigente y pertenece al cliente"""
    try:
        # Importaciones locales para evitar circulares
        from .models import PromocionReactivacion
        
        print(f"🎟️ Validando cupón: {codigo}")  # DEBUG
        
        # Normalizar código (mayúsculas, sin espacios)
        codigo_normalizado = codigo.strip().upper()
        
        # Buscar cupón
        try:
            promo = PromocionReactivacion.objects.get(codigo=codigo_normalizado)
        except PromocionReactivacion.DoesNotExist:
            return Response({
                'valido': False, 
                'mensaje': '❌ Código de cupón inválido.'
            }, status=404)
        
        # Validar vigencia
        if not promo.esta_vigente:
            if promo.estado == 'USADA':
                mensaje = 'Este cupón ya fue utilizado.'
            elif promo.estado == 'VENCIDA' or promo.fecha_vencimiento < timezone.now():
                mensaje = 'Este cupón ha expirado.'
            else:
                mensaje = 'Cupón no disponible.'
            
            return Response({
                'valido': False, 
                'mensaje': f'❌ {mensaje}'
            })
        
        # 🔥 NUEVO: Obtener información del cliente si está autenticado
        cliente_info = None
        if request.user.is_authenticated:
            # Verificar que el cupón sea para este cliente
            if promo.cliente and promo.cliente.id != request.user.id:
                return Response({
                    'valido': False,
                    'mensaje': '❌ Este cupón no está asignado a tu cuenta.'
                })
            
            cliente_info = {
                'id': request.user.id,
                'nombre': request.user.nombre
            }
        
        print(f"✅ Cupón válido: {promo.codigo} - {promo.descuento_porcentaje}%")  # DEBUG
        
        return Response({
            'valido': True,
            'descuento': float(promo.descuento_porcentaje),
            'mensaje': f'🎉 ¡Perfecto! Tenés un {promo.descuento_porcentaje}% de descuento.',
            'promo_id': promo.id,
            'codigo': promo.codigo,
            'cliente': cliente_info,
            'valido_hasta': promo.fecha_vencimiento.strftime('%d/%m/%Y') if promo.fecha_vencimiento else None
        })
        
    except Exception as e:
        print(f"💥 Error en validar_cupon: {str(e)}")
        return Response({
            'valido': False, 
            'mensaje': 'Error interno al validar el cupón.'
        }, status=500)
    
class StandardResultsSetPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = 'page_size'
    max_page_size = 100

#Marcaaaa
class MarcaViewSet(viewsets.ModelViewSet):
    queryset = Marca.objects.all()
    serializer_class = MarcaSerializer
    pagination_class = PageNumberPagination
    page_size = 10  # Asegúrate de usar esta clase
    search_fields = ['nombre', 'descripcion']
    ordering_fields = ['nombre', 'fecha_creacion', 'fecha_modificacion']
    ordering = ['nombre']

    @action(detail=True, methods=['patch'])
    def cambiar_estado(self, request, pk=None):
        marca = self.get_object()
        nuevo_estado = request.data.get('estado')
        
        if nuevo_estado in ['activo', 'inactivo']:
            marca.estado = nuevo_estado
            marca.save()
            serializer = self.get_serializer(marca)
            return Response({
                'status': 'Estado actualizado',
                'estado': marca.estado,
                'marca': serializer.data
            })
        return Response({'error': 'Estado inválido. Use "activo" o "inactivo".'}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get'])
    def estados(self, request):
        """Obtener lista de estados disponibles"""
        return Response([
            {'value': 'activo', 'label': 'Activo'},
            {'value': 'inactivo', 'label': 'Inactivo'}
        ])

    def get_queryset(self):
        queryset = super().get_queryset()
        
        # Filtrar por estado si se proporciona en query params
        estado = self.request.query_params.get('estado')
        if estado:
            queryset = queryset.filter(estado=estado)
            
        # Filtrar solo activas por defecto si no se especifica
        if not estado and self.request.query_params.get('todos') != 'true':
            queryset = queryset.filter(estado='activo')
            
        return queryset

    def destroy(self, request, *args, **kwargs):
        """Sobrescribir para hacer eliminación lógica en lugar de física"""
        instance = self.get_object()
        
        # Verificar si hay productos asociados
        productos_count = instance.producto_set.count()
        if productos_count > 0:
            return Response({
                'error': f'No se puede eliminar la marca porque tiene {productos_count} producto(s) asociado(s).',
                'suggestion': 'Cambie el estado a "inactivo" en su lugar.'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        self.perform_destroy(instance)
        return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def mis_turnos(request):
    """Devuelve SOLO los turnos del cliente logueado ordenados por fecha."""
    try:
        # 🚨 VERIFICAR SI EL USUARIO ES CLIENTE O ADMIN
        user_rol = None
        if hasattr(request.user, 'rol') and request.user.rol:
            user_rol = request.user.rol.nombre.upper()
        
        print(f"🔍 Usuario ID: {request.user.id}, Nombre: {request.user.nombre}, Rol: {user_rol}")
        
        # 🚨 SI ES ADMIN, BUSCAR TURNOS DE TODOS LOS CLIENTES (para testing)
        if user_rol in ['ADMIN', 'SUPERADMIN']:
            print("⚠️ Usuario es admin, mostrando turnos de prueba")
            # Crear datos de prueba o mostrar últimos turnos
            turnos = Turno.objects.all().order_by('-fecha', '-hora')[:5]
        else:
            # Cliente normal - sus propios turnos
            turnos = Turno.objects.filter(cliente=request.user).order_by('-fecha', '-hora')
        
        print(f"🔍 Turnos encontrados: {turnos.count()}")
        
        data = []
        ahora = timezone.now()
        from usuarios.models import ConfiguracionSistema
        margen_horas = ConfiguracionSistema.get_solo().margen_horas_cancelacion
        
        for t in turnos:
            # Calcular duración y nombre de servicios
            servicios_list = list(t.servicios.all())
            duracion = sum(s.duracion for s in servicios_list)
            servicios_str = ", ".join([s.nombre for s in servicios_list])
            
            # Lógica de cancelación (usa el margen configurado en Ajustes del Local)
            fecha_turno = timezone.make_aware(datetime.combine(t.fecha, t.hora))
            tiempo_restante = fecha_turno - ahora
            puede_cancelar = (
                t.estado in ['RESERVADO', 'CONFIRMADO'] and 
                tiempo_restante > timedelta(hours=margen_horas)
            )

            data.append({
                'id': t.id,
                'fecha': t.fecha.strftime("%Y-%m-%d"),
                'hora': t.hora.strftime("%H:%M"),
                'peluquero_nombre': f"{t.peluquero.nombre} {t.peluquero.apellido}",
                'servicios': servicios_str,
                'estado': t.estado,
                # Si ya se cobró el total, es PAGO TOTAL aunque el campo haya quedado
                # inconsistente (pagos por link/webhook que no normalizaron el tipo).
                'tipo_pago': (
                    'TOTAL' if t.tipo_pago == 'SENA_50'
                    and (t.monto_total or 0) > 0
                    and (t.monto_seña or 0) >= t.monto_total
                    else t.tipo_pago
                ),
                'medio_pago': t.medio_pago,  # ✅ AGREGADO
                'canal': t.canal,  # ✅ AGREGADO
                'monto_total': float(t.monto_total),
                'monto_seña': float(t.monto_seña),
                'saldo_a_favor': float(t.obtener_saldo_a_favor()),
                'puede_cancelar': puede_cancelar,
                'duracion': duracion
            })
            
        return Response(data)
        
    except Exception as e:
        print(f"Error en mis_turnos: {e}")
        import traceback
        traceback.print_exc()
        return Response({'error': str(e)}, status=500)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def listar_turnos_general(request):
    try:
        user = request.user
        # Obtenemos el rol de forma segura y limpia
        rol_nombre = user.rol.nombre.strip().upper() if user.rol else ''
        
        # 1. Queryset base con relaciones optimizadas
        turnos = Turno.objects.all().select_related(
            'cliente', 'peluquero', 'silla'
        ).prefetch_related('servicios').order_by('-fecha', '-hora')

        # 🛑 FILTRO DE PRIVACIDAD: Si es Peluquero, forzamos a que solo vea lo suyo
        # Usamos 'IN' por si el rol se llama 'PELUQUERO' o 'PELUQUEROS'
        if 'PELUQUERO' in rol_nombre:
            print(f"🔒 Filtrando turnos para el peluquero: {user.nombre}")
            turnos = turnos.filter(peluquero=user)

        # 2. Captura de parámetros de filtro desde la URL
        peluquero_id = request.GET.get('peluquero') or request.GET.get('peluquero_id')
        fecha_desde = request.GET.get('fecha_desde')
        fecha_hasta = request.GET.get('fecha_hasta')
        estado = request.GET.get('estado')
        canal = request.GET.get('canal')
        incluir_cancelados = request.GET.get('incluir_cancelados')

        # 3. Aplicación de filtros adicionales
        # Solo permitimos filtrar por "otro" peluquero si quien pide NO es peluquero
        if 'PELUQUERO' not in rol_nombre:
            if peluquero_id and peluquero_id != 'undefined' and peluquero_id != 'null':
                turnos = turnos.filter(peluquero_id=peluquero_id)

        if fecha_desde:
            turnos = turnos.filter(fecha__gte=fecha_desde)
        
        if fecha_hasta:
            turnos = turnos.filter(fecha__lte=fecha_hasta)
            
        if estado and estado != 'Todos':
            turnos = turnos.filter(estado=estado)
        elif not incluir_cancelados or incluir_cancelados == 'false':
            turnos = turnos.exclude(estado='CANCELADO')
            
        if canal and canal != 'Todos':
            turnos = turnos.filter(canal=canal)

        # =======================================================
        # 💳 FILTRO DE PAGO / TRANSACCIÓN
        # Misma fuente de verdad que el resto del sistema:
        #   Turno.calcular_saldo_pendiente() (expuesto como "saldo_pendiente"
        #   por TurnoSerializer) — NO se redefine la fórmula acá.
        # Reglas espejo de "Cobros Pendientes" del Dashboard:
        #   - "pendiente": saldo > 0, excluye CANCELADO y reembolso COMPLETADO
        #   - "pagado":    saldo == 0
        # =======================================================
        filtro_pago = request.GET.get('filtro_pago')
        if filtro_pago in ('pendiente', 'pagado'):
            turnos_filtrados_pago = []
            for t in turnos:
                saldo = t.calcular_saldo_pendiente()
                if filtro_pago == 'pendiente':
                    if t.estado != 'CANCELADO' and t.reembolso_estado != 'COMPLETADO' and saldo > 0:
                        turnos_filtrados_pago.append(t)
                elif saldo == 0:
                    turnos_filtrados_pago.append(t)
            turnos = turnos_filtrados_pago

        # 4. Serialización y respuesta
        serializer = TurnoSerializer(turnos, many=True)
        return Response(serializer.data)

    except Exception as e:
        print(f"❌ Error listar_turnos_general: {str(e)}")
        import traceback
        traceback.print_exc() # Esto te dirá en la terminal exactamente dónde falló
        return Response({'error': 'Error al obtener el listado de turnos.'}, status=500)
    
@api_view(['GET'])
@permission_classes([AllowAny]) # Cambialo a IsAuthenticated cuando quieras cerrar el grifo
def listado_auditoria(request):
    logs = Auditoria.objects.all().select_related('usuario').order_by('-fecha')
    serializer = AuditoriaSerializer(logs, many=True)
    return Response(serializer.data)

@api_view(['POST'])
@permission_classes([AllowAny])
def solicitar_reset_password(request):
    serializer = SolicitarResetPasswordSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=400)

    email = serializer.validated_data['email']
    
    try:
        usuario = Usuario.objects.get(correo=email)
        reset_token = PasswordResetToken.objects.create(usuario=usuario)
        
        # Link al Frontend
        link = f"http://localhost:5173/recuperar-password/{reset_token.token}"
        
        # --- DISEÑO DEL EMAIL HTML ---
        html_message = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <style>
                body {{ font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background-color: #f1f5f9; margin: 0; padding: 0; }}
                .container {{ max-width: 600px; margin: 40px auto; background-color: #ffffff; border-radius: 16px; overflow: hidden; box-shadow: 0 4px 6px rgba(0,0,0,0.1); }}
                .header {{ background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%); padding: 30px; text-align: center; }}
                .header h1 {{ color: #ffffff; margin: 0; font-size: 28px; letter-spacing: 1px; }}
                .content {{ padding: 40px 30px; color: #334155; text-align: center; }}
                .welcome {{ font-size: 20px; font-weight: 600; margin-bottom: 20px; color: #1e293b; }}
                .text {{ font-size: 16px; line-height: 1.6; margin-bottom: 30px; }}
                .btn {{ display: inline-block; background-color: #0ea5e9; color: #ffffff !important; padding: 16px 32px; border-radius: 12px; text-decoration: none; font-weight: bold; font-size: 16px; transition: background 0.3s; }}
                .btn:hover {{ background-color: #0284c7; }}
                .footer {{ background-color: #f8fafc; padding: 20px; text-align: center; font-size: 12px; color: #94a3b8; border-top: 1px solid #e2e8f0; }}
            </style>
        </head>
        <body>
            <div class="container">
                <div class="header">
                    <h1>HairSoft</h1>
                </div>
                <div class="content">
                    <div class="welcome">Hola, {usuario.nombre}</div>
                    <div class="text">
                        Recibimos una solicitud para restablecer tu contraseña. 
                        Si fuiste vos, hacé clic en el botón de abajo para crear una nueva.
                    </div>
                    
                    <a href="{link}" class="btn">Restablecer Contraseña</a>
                    
                    <div class="text" style="margin-top: 30px; font-size: 14px; color: #64748b;">
                        Si no solicitaste esto, podés ignorar este correo.
                    </div>
                </div>
            </div>
        </body>
        </html>
        """
        
        plain_message = strip_tags(html_message)
        
        send_mail(
            subject="🔐 Recuperación de Contraseña - HairSoft",
            message=plain_message, 
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[email],
            fail_silently=False,
            html_message=html_message 
        )
        
        return Response({"message": "Correo enviado."})

    except Usuario.DoesNotExist:
        return Response({"message": "Correo enviado."}) 

@api_view(['POST'])
@permission_classes([AllowAny])
def confirmar_reset_password(request):
    serializer = ResetPasswordConfirmarSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=400)

    token_str = serializer.validated_data['token']
    nueva_pass = serializer.validated_data['nueva_password']

    try:
        reset_token = PasswordResetToken.objects.get(token=token_str)
        
        if not reset_token.es_valido:
            return Response({"error": "El enlace ha expirado o ya fue usado."}, status=400)
            
        usuario = reset_token.usuario
        usuario.set_password(nueva_pass) # Hashea la contraseña
        usuario.save()
        
        # Quemar token
        reset_token.usado = True
        reset_token.save()
        
        return Response({"message": "¡Contraseña actualizada! Ya podés iniciar sesión."})

    except PasswordResetToken.DoesNotExist:
        return Response({"error": "Token inválido."}, status=400)

def procesar_pago_aprobado_mp(payment_id):
    """
    Punto de entrada para procesar un payment_id de Mercado Pago.
    Ejecuta el procesamiento dentro de un contexto de SISTEMA: todos los eventos
    generados quedan auditados como procesos automáticos (usuario SISTEMA).
    """
    from .auditoria_service import AuditoriaService
    with AuditoriaService.contexto_sistema('mercadopago_pago_aprobado'):
        return _procesar_pago_aprobado_mp(payment_id)


def _procesar_pago_aprobado_mp(payment_id):
    """
    Procesa un payment_id de Mercado Pago de forma 100% idempotente.
    Actualiza PedidoWeb, Turno o PagoTemporal y registra el movimiento en Caja
    si aún no fue registrado.
    """
    if not payment_id:
        return False

    try:
        from .mercadopago_service import MercadoPagoService
        mp_service = MercadoPagoService()
        payment_info = mp_service.sdk.payment().get(str(payment_id))

        if payment_info.get('status') != 200:
            print(f"❌ Error al consultar MP para payment_id {payment_id}. Status: {payment_info.get('status')}")
            return False

        payment_data = payment_info.get('response', {})
        estado = payment_data.get('status')
        monto = payment_data.get('transaction_amount')
        referencia = payment_data.get('external_reference', '')

        print(f"📌 [MP Processor] Estado: {estado} | Ref: {referencia} | Monto: ${monto} | ID: {payment_id}")

        if estado != 'approved':
            print(f"⏳ El pago {payment_id} está '{estado}'. No se procesa como aprobado.")
            return False

        id_obj = referencia.split('_')[1] if '_' in referencia else None
        if not id_obj:
            print(f"❌ No hay referencia válida en el pago {payment_id}: '{referencia}'.")
            return False

        concepto_caja = 'OTROS'
        descripcion_mov = f"Cobro Web #{id_obj} (MP: {payment_id})"
        turno_rel = None
        pedido_rel = None

        from usuarios.middleware import _thread_locals
        if not hasattr(_thread_locals, 'request_data') or _thread_locals.request_data is None:
            _thread_locals.request_data = {}

        # 1. Pago Temporal (previo a crear turno presencial)
        if 'TEMP_' in referencia.upper():
            uid_str = referencia.split('_')[1]
            from .models import PagoTemporal
            pago = PagoTemporal.objects.filter(uid=uid_str).first()
            if pago:
                pago.mp_payment_id = str(payment_id)
                pago.pagado = True
                pago.save()
                print(f"✅ Pago temporal {uid_str} actualizado con payment_id {payment_id}")
            else:
                print(f"⚠️ Pago temporal {uid_str} no encontrado")
            concepto_caja = None

        # 2. Saldo de Turno (pago del restante)
        elif 'TURNO_SALDO' in referencia.upper():
            turno_id = referencia.split('_')[2]
            concepto_caja = 'COBRO_RESTANTE'
            descripcion_mov = f"Pago saldo Turno #{turno_id} (MP: {payment_id})"
            from usuarios.models import Turno
            turno_rel = Turno.objects.filter(id=turno_id).first()
            if turno_rel:
                if str(turno_rel.mp_payment_id_saldo) != str(payment_id):
                    # El COBRO_RESTANTE se registra por servicio abajo; evitamos un EDITAR genérico
                    turno_rel._disable_audit = True
                    turno_rel.medio_pago_restante = 'MERCADO_PAGO'
                    turno_rel.mp_payment_id_saldo = str(payment_id)
                    turno_rel.tipo_pago = 'TOTAL'
                    turno_rel.monto_seña = (turno_rel.monto_seña or 0) + Decimal(str(monto))
                    turno_rel.save()

                    from .auditoria_service import AuditoriaService
                    AuditoriaService.registrar(
                        accion='COBRO_RESTANTE',
                        modelo_afectado='Turno',
                        objeto_id=turno_id,
                        detalles={'metodo': {'tipo': 'VALOR', 'valor': 'MERCADO_PAGO'},
                                  'monto': {'tipo': 'VALOR', 'valor': float(monto)}},
                        usuario=turno_rel.cliente,
                        contexto={'operacion': 'pago_saldo_mp_web', 'payment_id': str(payment_id)},
                    )
                print(f"✅ Saldo Turno {turno_id} actualizado en BD.")

        # 3. Pago asociado a un Turno (TURNO_id — tanto web como presencial)
        #     Un mp_payment_id aprobado significa que el pago es real e irrompible:
        #     no se debe sobreescbir ni reemplazar, y bloquea MP -> EFECTIVO.
        elif 'TURNO' in referencia.upper():
            turno_id = referencia.split('_')[1] if '_' in referencia else ''
            concepto_caja = 'TURNO_PRESENCIAL' if referencia.upper().startswith('TURNO_') else 'TURNO_WEB'
            descripcion_mov = f"Cobro Turno #{turno_id} (MP: {payment_id})"
            from usuarios.models import Turno, MovimientoCaja, SesionCaja
            turno_rel = Turno.objects.filter(id=turno_id).first()
            # Idempotencia Caja: no crear un segundo ingreso si el movimiento ya existe
            caja_ya_registrada = MovimientoCaja.objects.filter(descripcion=descripcion_mov).exists()
            if turno_rel:
                _thread_locals.request_data['user'] = getattr(turno_rel, 'cliente', None)
                # Si el turno YA tiene un mp_payment_id aprobado distinto, no reescribimos (idempotencia MP)
                if turno_rel.mp_payment_id and str(turno_rel.mp_payment_id) != str(payment_id):
                    print(f"⚠️ Turno {turno_id} ya tenía mp_payment_id={turno_rel.mp_payment_id}. El pago aprobado es irrompible; no se sobre-escribe.")
                    return True
                turno_rel.mp_payment_id = str(payment_id)
                turno_rel.medio_pago = 'MERCADO_PAGO'
                if turno_rel.estado == 'PENDIENTE':
                    turno_rel.estado = 'RESERVADO'
                # Marcamos el estado de pago consistente: si el monto aprobado == monto_total => TOTAL; si < total => SENA_50
                monto_aprobado = Decimal(str(monto or 0))
                if monto_aprobado >= (turno_rel.monto_total or 0):
                    turno_rel.tipo_pago = 'TOTAL'
                    turno_rel.monto_seña = turno_rel.monto_total
                else:
                    # seña parcial: conserva cualquier monto_seña previo y registra el cobrado parcialmente
                    if not turno_rel.tipo_pago or turno_rel.tipo_pago == 'PENDIENTE':
                        turno_rel.tipo_pago = 'SENA_50'
                    turno_rel.monto_seña = (turno_rel.monto_seña or Decimal('0')) + monto_aprobado
                turno_rel.save()
                print(f"✅ Turno {turno_id} actualizado en BD (mp_payment_id={payment_id}, medio={turno_rel.medio_pago}, tipo={turno_rel.tipo_pago}).")

        # 4. Actualizar Pedido Web
        elif 'PEDIDO' in referencia.upper():
            concepto_caja = 'PEDIDO_WEB'
            descripcion_mov = f"Pago Pedido Web #{id_obj} (MP: {payment_id})"
            from usuarios.models import PedidoWeb, Notificacion
            pedido_rel = PedidoWeb.objects.filter(id=id_obj).first()
            if pedido_rel:
                _thread_locals.request_data['user'] = pedido_rel.cliente
                if pedido_rel.estado == PedidoWeb.ESTADO_CANCELADO:
                    print(f"⚠️ Pedido web {id_obj} está cancelado; no se reactiva por webhook MP.")
                else:
                    pedido_rel.estado = PedidoWeb.ESTADO_PAGADO
                    pedido_rel.mp_payment_id = str(payment_id)
                    pedido_rel.save()
                    print(f"✅ Pedido {id_obj} actualizado en BD a PAGADO.")

                if not Notificacion.objects.filter(tipo='PEDIDO', mensaje__contains=f'#{id_obj}').exists():
                    Notificacion.objects.create(
                        tipo='PEDIDO',
                        mensaje=f'Nuevo pedido web #{id_obj} abonado (${monto}).',
                        link='/pedidos-web-admin'
                    )

        # 5. Creación del Movimiento de Caja (Idempotente)
        if concepto_caja:
            from usuarios.models import MovimientoCaja, SesionCaja
            if MovimientoCaja.objects.filter(descripcion=descripcion_mov).exists():
                print(f"⚠️ El pago MP {payment_id} ya está registrado en caja. Ignorando duplicado.")
            else:
                sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
                MovimientoCaja.objects.create(
                    sesion_caja=sesion_abierta,
                    tipo='INGRESO',
                    metodo_pago='MERCADO_PAGO',
                    concepto=concepto_caja,
                    monto=monto,
                    descripcion=descripcion_mov,
                    turno_relacionado=turno_rel,
                )

                estado_caja = f"en Caja #{sesion_abierta.id}" if sesion_abierta else "como HUÉRFANO (caja cerrada)"
                print(f"💰 ¡PAGO APROBADO! ${monto} guardado {estado_caja}")

        return True

    except Exception as e:
        print(f"❌ Error al procesar pago MP {payment_id}: {e}")
        import traceback
        print(traceback.format_exc())
        return False

@csrf_exempt
def mercadopago_webhook(request):
    if request.method != 'POST':
        return HttpResponse(status=405)

    try:
        print(f"\n--- 🔔 WEBHOOK DE MERCADO PAGO RECIBIDO ---")
        print(f"GET params: {request.GET}")
        
        data = {}
        if request.body:
            try:
                data = json.loads(request.body.decode('utf-8'))
                print(f"JSON Body: {data}")
            except Exception as e:
                print(f"Error decodificando body: {e}")

        topic = request.GET.get('topic') or data.get('type')
        resource = request.GET.get('resource') or data.get('resource', '')

        # 1. SOPORTE PARA MERCHANT_ORDER (Admite merchant_order sin ignorarlo)
        if topic == 'merchant_order' or 'merchant_orders' in str(resource) or data.get('action') == 'payment.created':
            order_id = request.GET.get('id') or (data.get('data', {}).get('id') if isinstance(data.get('data'), dict) else None) or data.get('id')
            if not order_id and resource:
                parts = str(resource).rstrip('/').split('/')
                if parts and parts[-1].isdigit():
                    order_id = parts[-1]

            print(f"🔎 Webhook merchant_order detectado. ID orden: {order_id}")
            if order_id:
                try:
                    from .mercadopago_service import MercadoPagoService
                    mp_service = MercadoPagoService()
                    order_info = mp_service.sdk.merchant_order().get(str(order_id))
                    
                    if order_info.get('status') == 200:
                        order_data = order_info.get('response', {})
                        payments = order_data.get('payments', [])
                        print(f"📦 Merchant Order {order_id} contiene {len(payments)} pagos")
                        for p in payments:
                            if p.get('status') == 'approved':
                                pay_id = p.get('id')
                                procesar_pago_aprobado_mp(pay_id)
                        
                        # Fallback si merchant_order no devuelve lista de pagos o da vacía pero tiene external_reference
                        if not payments and order_data.get('external_reference'):
                            ext_ref = order_data.get('external_reference')
                            print(f"🔍 Buscando pagos por external_reference desde merchant_order: {ext_ref}")
                            search_res = mp_service.sdk.payment().search({'external_reference': ext_ref})
                            if search_res.get('status') == 200:
                                for p in search_res.get('response', {}).get('results', []):
                                    if p.get('status') == 'approved':
                                        procesar_pago_aprobado_mp(p.get('id'))
                    else:
                        print(f"⚠️ No se pudo consultar merchant_order {order_id} (Status: {order_info.get('status')}). Intentando búsqueda por pagos recientes.")
                except Exception as ex:
                    print(f"⚠️ Excepción procesando merchant_order {order_id}: {ex}")

            return HttpResponse(status=200)

        # 2. CAPTURA A PRUEBA DE BALAS DEL PAYMENT_ID
        payment_id = None
        if 'data.id' in request.GET:
            payment_id = request.GET.get('data.id')
        elif 'id' in request.GET:
            payment_id = request.GET.get('id')
        elif 'data' in data and isinstance(data['data'], dict) and 'id' in data['data']:
            payment_id = data['data']['id']
        elif 'id' in data:
            payment_id = data['id']
        elif resource and 'payments' in str(resource):
            parts = str(resource).rstrip('/').split('/')
            if parts and parts[-1].isdigit():
                payment_id = parts[-1]

        if not payment_id:
            print("❌ No se encontró payment_id en la petición.")
            return HttpResponse(status=200)

        print(f"🔎 ID del pago a consultar en MP: {payment_id}")
        procesar_pago_aprobado_mp(payment_id)

    except Exception as e:
        print(f"❌ Error webhook crítico: {e}")
        import traceback
        print(traceback.format_exc())

    return HttpResponse(status=200)

class PaginacionReportesHairSoft(PageNumberPagination):
    page_size = 15
    page_size_query_param = 'page_size'
    max_page_size = 100

    def get_paginated_response(self, data):
        user = self.request.user
        nombre_emisor = f"{getattr(user, 'nombre', '')} {getattr(user, 'apellido', '')}".strip() or user.username if user.is_authenticated else "Anónimo"
        
        # Traemos la config para mandarla en cada reporte
        config = ConfiguracionSistema.get_solo()

        return Response({
            'count': self.page.paginator.count,
            'total_pages': self.page.paginator.num_pages,
            'current_page': self.page.number,
            'next': self.get_next_link(),
            'previous': self.get_previous_link(),
            'usuario_emisor': nombre_emisor,
            'fecha_reporte': timezone.now().strftime("%d/%m/%Y %H:%M"),
            # AGREGAMOS ESTO:
            'empresa': {
                'razon_social': config.razon_social,
                'cuil_cuit': config.cuil_cuit,
                'direccion': config.direccion,
                'telefono': config.telefono,
                'email': config.email
            },
            'results': data
        })

# ================================
# ✅ DEBUG PARA AUDITORÍA - VERSIÓN CORREGIDA
# ================================
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def debug_auditoria(request):
    from .models import Auditoria

    # Solo personal autorizado puede inspeccionar el historial
    from .api_views import EsAuditorPermiso
    if not EsAuditorPermiso().has_permission(request, None):
        return Response({'error': 'No tenés permiso para ver la auditoría'}, status=403)
    
    total = Auditoria.objects.count()
    
    # ✅ VERIFICAR SI HAY DATOS
    if total == 0:
        return Response({
            'total_registros': 0,
            'mensaje': '⚠️ La tabla auditoría está vacía',
            'instruccion': 'Ejecuta: python manage.py crear_datos_prueba_auditoria',
            'status': 'OK pero sin datos'
        })
    
    ultimos = Auditoria.objects.select_related('usuario').order_by('-fecha')[:5]
    
    data = []
    for log in ultimos:
        # ✅ CORREGIDO: Usar 'correo' en vez de 'email'
        usuario_info = 'Anónimo'
        if log.usuario:
            # Intenta con diferentes nombres de campo
            if hasattr(log.usuario, 'correo'):
                usuario_info = log.usuario.correo
            elif hasattr(log.usuario, 'email'):
                usuario_info = log.usuario.email
            elif hasattr(log.usuario, 'username'):
                usuario_info = log.usuario.username
            else:
                usuario_info = f"Usuario ID: {log.usuario.id}"
        
        data.append({
            'id': log.id,
            'usuario': usuario_info,
            'accion': log.accion,
            'modelo': log.modelo_afectado,
            'fecha': log.fecha.strftime('%Y-%m-%d %H:%M:%S'),
            'ip': log.ip_address or 'No registrada'
        })
    
    return Response({
        'total_registros': total,
        'ultimos_5': data,
        'endpoint_real': '/api/auditoria/',
        'status': '✅ Debug funcionando',
        'nota': f'Hay {total} registros en la tabla auditoría'
    })

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def gestionar_configuracion(request):
    config = ConfiguracionSistema.get_solo()
    
    if request.method == 'GET':
        serializer = ConfiguracionSistemaSerializer(config, context={'request': request})
        return Response(serializer.data)
    
    serializer = ConfiguracionSistemaSerializer(
        config, 
        data=request.data, 
        partial=True, 
        context={'request': request}
    )
    
    if serializer.is_valid():
        serializer.save()
        return Response(serializer.data)
    
    return Response(serializer.errors, status=400)


def oferta_info_api(request, turno_id, token):
    """API para que el frontend obtenga info de la oferta - REQUERIDA"""
    try:
        turno = get_object_or_404(Turno, id=turno_id)
        
        # Validar token
        if not turno.token_reoferta or str(turno.token_reoferta) != token:
            return JsonResponse({'error': 'Token inválido'}, status=400)
        
        # Obtener datos básicos
        datos = {
            'success': True,
            'turno_id': turno_id,
            'fecha': str(turno.fecha),
            'hora': str(turno.hora),
            'token': token,
            'peluquero': {
                'id': turno.peluquero.id,
                'nombre': turno.peluquero.nombre,
                'apellido': turno.peluquero.apellido
            } if turno.peluquero else None,
            'estado': turno.estado
        }
        
        from usuarios.turno_service import ReofertaAutomaticaService
        datos_detallados, error = ReofertaAutomaticaService.obtener_datos_oferta_previa(turno_id, token)
        
        if datos_detallados:
            datos.update(datos_detallados)
        
        return JsonResponse(datos)
        
    except Exception as e:
        return JsonResponse({'error': str(e)}, status=500)

@api_view(['POST'])
@authentication_classes([])
@permission_classes([AllowAny])  # Permite acceso sin autenticación (usuario recibe link)
def aceptar_oferta_turno(request, turno_id, token):
    """✅ ENDPOINT CORREGIDO - Cliente acepta oferta por WhatsApp"""
    try:
        from usuarios.turno_service import ReofertaAutomaticaService
        from usuarios.models import Turno, InteresTurnoLiberado
        
        turno = get_object_or_404(Turno, id=turno_id)
        
        # Validar token
        if not turno.token_reoferta or str(turno.token_reoferta) != token:
            return Response({'error': 'Token inválido'}, status=400)
        
        if turno.estado != 'CANCELADO':
            return Response({'error': 'Este turno ya no está disponible'}, status=400)
        
        # Buscar interesado que debe aceptar
        interesado = InteresTurnoLiberado.objects.filter(
            turno_liberado=turno,
            estado_oferta='enviada'
        ).first()
        
        if not interesado:
            return Response({'error': 'Oferta no encontrada o ya fue aceptada'}, status=400)
        
        # ✅ EJECUTAR CANJE SIN REEMBOLSO (el que acepta NO recibe reembolso)
        success, message, saldo_a_favor = ReofertaAutomaticaService.ejecutar_canje(interesado, turno)
        
        if not success:
            return Response({'error': message}, status=400)
        
        # El saldo puede venir del canje o reconstruirse del turno de origen
        turno_canjeado = Turno.objects.filter(
            cliente=interesado.cliente,
            obs_cancelacion='Turno obtenido por canje',
            fecha=turno.fecha,
            hora=turno.hora,
        ).order_by('-id').first()
        saldo_respuesta = float(turno_canjeado.obtener_saldo_a_favor()) if turno_canjeado else float(saldo_a_favor or 0)
        
        return Response({
            'success': True,
            'message': '¡Felicidades! Turno reservado exitosamente',
            'turno_id': turno_id,
            'cliente': interesado.cliente.nombre,
            'saldo_a_favor': saldo_respuesta,
        })
        
    except Exception as e:
        return Response({'error': str(e)}, status=500)

def exportar_listado_ventas_pdf(request):
    if not getattr(request.user, 'is_authenticated', False):
        return JsonResponse({'error': 'Autenticación requerida.'}, status=401)
    if not es_admin_o_recepcion(request.user):
        return JsonResponse({'error': 'No tiene permiso para exportar el listado de ventas.'}, status=403)
    datos_emision = obtener_datos_emision(request)
    config = None
    try:
        from .models import Venta, ConfiguracionSistema
        from datetime import datetime

        fecha_desde = request.GET.get('fecha_desde')
        fecha_hasta = request.GET.get('fecha_hasta')
        metodo_pago = request.GET.get('metodo_pago')
        tipo = request.GET.get('tipo')
        estado = request.GET.get('estado')

        queryset = Venta.objects.all().order_by('-fecha')

        if fecha_desde:
            queryset = queryset.filter(fecha__date__gte=fecha_desde)
        if fecha_hasta:
            queryset = queryset.filter(fecha__date__lte=fecha_hasta)

        if metodo_pago:
            if 'MERCADO' in metodo_pago.upper():
                queryset = queryset.filter(medio_pago__tipo__icontains='MERCADO')
            else:
                queryset = queryset.filter(medio_pago__tipo=metodo_pago)

        if tipo:
            tipos_list = [t.strip() for t in tipo.split(',')]
            queryset = queryset.filter(tipo__in=tipos_list)

        if estado == 'activa':
            queryset = queryset.filter(anulada=False)
        elif estado == 'anulada':
            queryset = queryset.filter(anulada=True)

        ventas = list(queryset)
        config = ConfiguracionSistema.get_solo()

        filtros_dict = {
            'fecha_desde': fecha_desde,
            'fecha_hasta': fecha_hasta,
            'metodo_pago': metodo_pago,
            'tipo': tipo,
            'estado': estado,
        }

        pdf_bytes = generar_reporte_ventas(ventas, filtros_dict, datos_emision, config)

        response = HttpResponse(pdf_bytes, content_type='application/pdf')
        fecha_archivo = datetime.strptime(
            datos_emision['fecha_emision'], '%d/%m/%Y %H:%M:%S'
        ).strftime('%Y%m%d_%H%M%S')
        response['Content-Disposition'] = f'attachment; filename="reporte_ventas_{fecha_archivo}.pdf"'
        return response

    except Exception as e:
        import traceback
        traceback.print_exc()
        mensaje = f"ERROR al generar reporte:\n{str(e)}"
        pdf_error = generar_pdf_error(mensaje, config, datos_emision)
        return HttpResponse(pdf_error, content_type='application/pdf', status=500)

@api_view(['GET'])
@permission_classes([AllowAny])
def obtener_ocupacion_grilla(request):
    fecha_str = request.GET.get('fecha')
    peluquero_id = request.GET.get('peluquero_id')
    silla_id = request.GET.get('silla_id')

    if not fecha_str or not peluquero_id:
        return Response({'ocupados': {}})

    try:
        fecha_obj = datetime.strptime(fecha_str, "%Y-%m-%d").date()
        sillas_totales = Silla.objects.filter(activa=True).count()
        
        turnos_del_dia = Turno.objects.filter(
            fecha=fecha_obj,
            estado__in=['RESERVADO', 'COMPLETADO']
        ).exclude(estado='CANCELADO').prefetch_related('servicios')

        minutos_ocupados = {} # 🔥 AHORA ES UN DICCIONARIO
        ocupacion_global_por_minuto = {}

        for t in turnos_del_dia:
            duracion = getattr(t, 'duracion_total', 0)
            if not duracion:
                if t.servicios.exists():
                    duracion = sum(s.duracion for s in t.servicios.all())
                else:
                    duracion = 30
            
            inicio_minutos = t.hora.hour * 60 + t.hora.minute
            fin_minutos = inicio_minutos + duracion

            es_del_peluquero = str(t.peluquero_id) == str(peluquero_id)
            es_de_la_silla = str(t.silla_id) == str(silla_id) if silla_id and silla_id != 'null' else False

            for m in range(inicio_minutos, fin_minutos):
                hora_str_min = f"{m // 60:02d}:{m % 60:02d}"
                
                ocupacion_global_por_minuto[hora_str_min] = ocupacion_global_por_minuto.get(hora_str_min, 0) + 1
                
                if es_del_peluquero:
                    minutos_ocupados[hora_str_min] = 'PELUQUERO'
                elif es_de_la_silla:
                    if hora_str_min not in minutos_ocupados:
                        minutos_ocupados[hora_str_min] = 'SILLA'

        if sillas_totales > 0:
            for minuto_str, cantidad in ocupacion_global_por_minuto.items():
                if cantidad >= sillas_totales:
                    if minuto_str not in minutos_ocupados:
                        minutos_ocupados[minuto_str] = 'LOCAL_LLENO'

        return Response({'ocupados': minutos_ocupados})

    except Exception as e:
        import traceback
        traceback.print_exc()
        return Response({'error': str(e)}, status=500)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def historial_stock_producto(request, producto_id):
    """Devuelve el historial de ajustes de stock de un producto específico."""
    try:
        from .models import HistorialStock
        historial = HistorialStock.objects.filter(producto_id=producto_id).order_by('-fecha')
        
        datos = []
        for h in historial:
            diferencia = h.cantidad_nueva - h.cantidad_anterior
            datos.append({
                'id': h.id,
                'fecha': h.fecha,
                'cantidad_anterior': h.cantidad_anterior,
                'cantidad_nueva': h.cantidad_nueva,
                'diferencia': diferencia,
                'motivo': h.motivo,
                'usuario': f"{h.usuario.nombre} {h.usuario.apellido}" if h.usuario else "Sistema",
                'tipo_ajuste': h.tipo_ajuste
            })
            
        return Response(datos, status=200)
    except Exception as e:
        return Response({'error': str(e)}, status=400)

# ==============================================================================
# MÓDULO DE CAJAS
# ==============================================================================

class CajaViewSet(viewsets.ModelViewSet):
    """
    CRUD básico para gestionar las cajas físicas del local (Ej: 'Caja Principal')
    """
    queryset = Caja.objects.all()
    serializer_class = CajaSerializer
    permission_classes = [IsAuthenticated]


def validar_egreso_saldo(sesion, metodo_pago, monto):
    """
    Valida que un egreso no deje el saldo esperado de la sesión en negativo.

    Regla de negocio: la caja nunca debe quedar con saldo esperado negativo.
    Si el egreso supera el saldo disponible del método, se bloquea y se exige
    regularizar (ej. registrar primero un ingreso manual "Aporte del dueño").

    Devuelve una tupla (ok, disponible, faltante):
      - ok: bool (True si el egreso está permitido)
      - disponible: Decimal (saldo esperado actual del método)
      - faltante: Decimal (cuánto falta para poder hacer el egreso, 0 si ok)
    """
    def sum_m(tipo):
        return sesion.movimientos.filter(metodo_pago=metodo_pago, tipo=tipo).aggregate(t=Sum('monto'))['t'] or Decimal('0')

    base = sesion.saldo_inicial_efectivo if metodo_pago == 'EFECTIVO' else sesion.saldo_inicial_mp
    disponible = base + sum_m('INGRESO') - sum_m('EGRESO')

    monto_dec = Decimal(str(monto))
    # Tolerancia de centavos: solo bloquea si deja el saldo efectivamente negativo
    if disponible - monto_dec < -Decimal('0.01'):
        faltante = monto_dec - disponible
        if faltante < Decimal('0'):
            faltante = Decimal('0')
        return False, disponible, faltante
    return True, disponible, Decimal('0')


class SesionCajaViewSet(viewsets.ModelViewSet):
    queryset = SesionCaja.objects.all().order_by('-id')
    serializer_class = SesionCajaSerializer
    permission_classes = [IsAuthenticated]

    @action(detail=False, methods=['GET'])
    def actual(self, request):
        sesion = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
        if sesion:
            return Response(self.get_serializer(sesion).data)
        return Response({'mensaje': 'No hay ninguna caja abierta en este momento.'}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'])
    @transaction.atomic
    def abrir(self, request):
        if SesionCaja.objects.filter(fecha_cierre__isnull=True).exists():
            return Response({'error': 'Ya existe una caja abierta. Cierrela antes de abrir otra.'}, status=status.HTTP_400_BAD_REQUEST)
        
        caja_id = request.data.get('caja')
        saldo_inicial_efvo = Decimal(str(request.data.get('saldo_inicial_efectivo', 0.00)))
        saldo_inicial_mp = Decimal(str(request.data.get('saldo_inicial_mp', 0.00)))
        
        caja = get_object_or_404(Caja, id=caja_id, activa=True)
        sesion = SesionCaja.objects.create(
            caja=caja, 
            usuario_apertura=request.user, 
            saldo_inicial_efectivo=saldo_inicial_efvo,
            saldo_inicial_mp=saldo_inicial_mp
        )
        
        MovimientoCaja.objects.filter(sesion_caja__isnull=True).update(sesion_caja=sesion)
        return Response({'mensaje': 'Caja abierta correctamente.', 'sesion': self.get_serializer(sesion).data}, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['POST'])
    @transaction.atomic
    def cerrar(self, request, pk=None):
        sesion = self.get_object()
        if not sesion.esta_abierta:
            return Response({'error': 'La sesión ya está cerrada.'}, status=status.HTTP_400_BAD_REQUEST)

        # 1. Calcular Esperado POR MÉTODO
        movs = sesion.movimientos.all()
        def sum_m(metodo, tipo):
            return movs.filter(metodo_pago=metodo, tipo=tipo).aggregate(t=Sum('monto'))['t'] or Decimal('0')

        esp_ef = sesion.saldo_inicial_efectivo + sum_m('EFECTIVO', 'INGRESO') - sum_m('EFECTIVO', 'EGRESO')
        esp_mp = sesion.saldo_inicial_mp + sum_m('MERCADO_PAGO', 'INGRESO') - sum_m('MERCADO_PAGO', 'EGRESO')

        # 🔥 Guardia: No se puede cerrar la caja con saldo esperado NEGATIVO.
        # Evita el arqueo inválido tipo "SOBRANTE" cuando en realidad hubo egresos sin respaldo.
        if esp_ef < -Decimal('0.01') or esp_mp < -Decimal('0.01'):
            return Response(
                {'error': (
                    f"No se puede cerrar la caja con saldo esperado negativo. "
                    f"Efectivo: ${esp_ef:.2f} | Mercado Pago: ${esp_mp:.2f}. "
                    f"Registrá un ingreso (ej. Aporte del dueño) para regularizar antes del arqueo."
                )},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Función auxiliar segura para parsear decimales
        def parse_decimal(val):
            if val is None or val == '':
                return Decimal('0.00')
            try:
                return Decimal(str(val))
            except Exception:
                return Decimal('0.00')

        # 2. Capturar Real declarado por el cajero
        real_ef = parse_decimal(request.data.get('saldo_final_efectivo_real'))
        real_mp = parse_decimal(request.data.get('saldo_final_mp_real'))

        diferencia_ef = real_ef - esp_ef
        diferencia_mp = real_mp - esp_mp

        observaciones = request.data.get('observaciones', '').strip()

        # 3. Validar Descuadre por cada método
        if (abs(diferencia_ef) > Decimal('0.01') or abs(diferencia_mp) > Decimal('0.01')) and not observaciones:
            return Response(
                {'error': f'Diferencia efectivo: ${abs(diferencia_ef):.2f} | Diferencia MP: ${abs(diferencia_mp):.2f}. Ingrese el motivo obligatoriamente.'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # 4. Guardar
        sesion.saldo_final_efectivo_real = real_ef
        sesion.saldo_final_mp_real = real_mp
        sesion.observaciones = observaciones
        sesion.fecha_cierre = timezone.now()
        sesion.usuario_cierre = request.user
        sesion.save()

        return Response({'mensaje': 'Caja cerrada correctamente.', 'sesion': self.get_serializer(sesion).data})
    
    @action(detail=True, methods=['GET'])
    def reporte(self, request, pk=None):
        """Genera y descarga el reporte PDF Z de cualquier caja cerrada (Historial)"""
        if not es_admin_o_recepcion(request.user):
            raise PermissionDenied('No tiene permiso para descargar cierres de caja.')
        sesion = self.get_object()
        
        if sesion.esta_abierta:
            return Response({'error': 'La caja debe estar cerrada para emitir el reporte Z.'}, status=400)
            
        movimientos = sesion.movimientos.all().order_by('fecha')
        
        try:
            config = ConfiguracionSistema.get_solo()
        except:
            config = None

        pdf_bytes = generar_cierre_caja_pdf(
            sesion, movimientos, config, obtener_datos_emision(request)
        )

        response = HttpResponse(pdf_bytes, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="Cierre_Caja_{sesion.id}.pdf"'
        return response

    @action(detail=True, methods=['GET'])
    def balance(self, request, pk=None):
        sesion = self.get_object()
        movs = sesion.movimientos.all()
        def sum_m(metodo, tipo): return movs.filter(metodo_pago=metodo, tipo=tipo).aggregate(t=Sum('monto'))['t'] or Decimal('0')
        
        esp_ef = sesion.saldo_inicial_efectivo + sum_m('EFECTIVO', 'INGRESO') - sum_m('EFECTIVO', 'EGRESO')
        esp_mp = sesion.saldo_inicial_mp + sum_m('MERCADO_PAGO', 'INGRESO') - sum_m('MERCADO_PAGO', 'EGRESO')
        
        return Response({
            'saldo_inicial_efectivo': sesion.saldo_inicial_efectivo,
            'saldo_inicial_mp': sesion.saldo_inicial_mp,
            'esperado_efectivo': esp_ef, 
            'esperado_mp': esp_mp
        })

    # 🔥 NUEVO ENDPOINT PARA DESCARGAR PDF
    @action(detail=True, methods=['GET'])
    def descargar_pdf(self, request, pk=None):
        if not es_admin_o_recepcion(request.user):
            raise PermissionDenied('No tiene permiso para descargar cierres de caja.')
        sesion = self.get_object()
        movimientos = sesion.movimientos.all().order_by('fecha')
        
        try:
            config = ConfiguracionSistema.get_solo()
        except:
            config = None

        pdf_bytes = generar_cierre_caja_pdf(
            sesion, movimientos, config, obtener_datos_emision(request)
        )

        response = HttpResponse(pdf_bytes, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="Cierre_Caja_{sesion.id}.pdf"'
        return response

class MovimientoCajaViewSet(viewsets.ModelViewSet):
    """
    Gestiona el historial del dinero. Las ventas crearán movimientos automáticamente, 
    pero esto sirve para consultar o cargar gastos manuales (yerba, retiro de dueño).
    """
    queryset = MovimientoCaja.objects.all().order_by('-fecha')
    serializer_class = MovimientoCajaSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        """Permite filtrar en la URL por ?sesion_caja=2"""
        qs = super().get_queryset()
        sesion_id = self.request.query_params.get('sesion_caja')
        if sesion_id:
            qs = qs.filter(sesion_caja_id=sesion_id)
        return qs

    @action(detail=False, methods=['GET'])
    def pendientes(self, request):
        """
        Endpoint clave para el Front: pregunta si hay plata de la madrugada 
        para avisarle al recepcionista antes de que haga clic en 'Abrir Caja'.
        """
        huerfanos = MovimientoCaja.objects.filter(sesion_caja__isnull=True)
        total = huerfanos.aggregate(t=Sum('monto'))['t'] or 0
        return Response({
            'cantidad': huerfanos.count(),
            'total_dinero': total,
            'movimientos': self.get_serializer(huerfanos, many=True).data
        })

    def perform_create(self, serializer):
        """Si un empleado carga un gasto manual, lo metemos en la caja abierta actual y auditamos"""
        sesion_abierta = SesionCaja.objects.filter(fecha_cierre__isnull=True).first()
        if not sesion_abierta:
            raise serializers.ValidationError({"error": "No puede registrar movimientos manuales si la caja está cerrada."})

        # 🔥 Validar que un EGRESO no deje el saldo esperado en negativo
        tipo = serializer.validated_data.get('tipo')
        metodo_pago = serializer.validated_data.get('metodo_pago')
        monto = serializer.validated_data.get('monto')
        if tipo == 'EGRESO':
            ok, disponible, faltante = validar_egreso_saldo(sesion_abierta, metodo_pago, monto)
            if not ok:
                nombre_metodo = 'Mercado Pago' if metodo_pago == 'MERCADO_PAGO' else 'Efectivo'
                raise serializers.ValidationError({
                    "error": (
                        f"Saldo insuficiente de {nombre_metodo}. "
                        f"Disponible: ${float(disponible):,.2f}. Egreso: ${float(monto):,.2f}. "
                        f"Faltan: ${float(faltante):,.2f}. "
                        f"Registrá primero un ingreso (ej. Aporte del dueño)."
                    )
                })

        movimiento = serializer.save(sesion_caja=sesion_abierta)
        # El registro de auditoría lo genera automáticamente la señal post_save
        # de MovimientoCaja (INGRESO_MANUAL / EGRESO_MANUAL), evitando duplicados.

# reportes de turnos y pedidos web
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def descargar_comprobante_turno(request, turno_id):
    datos_emision = obtener_datos_emision(request)
    turno = get_object_or_404(Turno, id=turno_id)
    if not puede_descargar_comprobante(request.user, turno.cliente_id):
        raise PermissionDenied('No tiene permiso para descargar este comprobante.')
    try:
        pdf_content = generar_comprobante_turno(turno, datos_emision)

        response = HttpResponse(pdf_content, content_type='application/pdf')
        filename = f"Comprobante_Turno_{turno.id}.pdf"
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response
    except Exception as e:
        mensaje = f"Error generando comprobante de turno: {str(e)}"
        pdf_error = generar_pdf_error(mensaje, datos_emision=datos_emision)
        return HttpResponse(pdf_error, content_type='application/pdf', status=500)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def descargar_comprobante_pedido_web(request, pedido_id):
    datos_emision = obtener_datos_emision(request)
    pedido = get_object_or_404(PedidoWeb, id=pedido_id)
    if not puede_descargar_comprobante(request.user, pedido.cliente_id):
        raise PermissionDenied('No tiene permiso para descargar este comprobante.')
    try:
        pdf_content = generar_comprobante_pedido_web(pedido, datos_emision)

        response = HttpResponse(pdf_content, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="Comprobante_Compra_{pedido.id}.pdf"'
        return response
    except Exception as e:
        mensaje = f"Error generando comprobante: {str(e)}"
        pdf_error = generar_pdf_error(mensaje, datos_emision=datos_emision)
        return HttpResponse(pdf_error, content_type='application/pdf', status=500)


# ====================================================================
# PDFs institucionales que reemplazan a los generados en el navegador
# ====================================================================
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def descargar_balance_operativo_pdf(request):
    """Genera el Balance Operativo usando exactamente los datos de /api/dashboard/."""
    if not es_admin_o_recepcion(request.user):
        raise PermissionDenied('No tiene permiso para descargar el balance operativo.')
    from rest_framework.test import APIRequestFactory, force_authenticate

    datos_emision = obtener_datos_emision(request)
    config = None
    try:
        fabrica = APIRequestFactory()
        params = request.query_params.dict()
        interna = fabrica.get('/api/dashboard/', data=params)
        force_authenticate(interna, user=request.user)
        respuesta = dashboard_data(interna)
        if getattr(respuesta, 'status_code', 200) != 200:
            raise RuntimeError(f"El servicio de dashboard devolvió {respuesta.status_code}")
        config = ConfiguracionSistema.get_solo()
        pdf_bytes = generar_balance_operativo_pdf(
            respuesta.data, config, datos_emision, params
        )
        response = HttpResponse(pdf_bytes, content_type='application/pdf')
        fecha_archivo = datetime.strptime(
            datos_emision['fecha_emision'], '%d/%m/%Y %H:%M:%S'
        ).strftime('%Y%m%d_%H%M%S')
        response['Content-Disposition'] = (
            f'attachment; filename="Balance_Operativo_{fecha_archivo}.pdf"'
        )
        return response
    except Exception as e:
        traceback.print_exc()
        pdf_error = generar_pdf_error(f"ERROR al generar reporte:\n{str(e)}", config, datos_emision)
        return HttpResponse(pdf_error, content_type='application/pdf', status=500)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def descargar_reporte_estrategico_pdf(request):
    """Genera el Reporte Estratégico usando exactamente los datos de /api/estadisticas/."""
    if not es_admin_o_recepcion(request.user):
        raise PermissionDenied('No tiene permiso para descargar el reporte estratégico.')
    from rest_framework.test import APIRequestFactory, force_authenticate
    from .api_views import EstadisticasDashboardAPIView

    datos_emision = obtener_datos_emision(request)
    config = None
    try:
        fecha_inicio = request.query_params.get('fecha_inicio')
        fecha_fin = request.query_params.get('fecha_fin')
        fabrica = APIRequestFactory()
        parametros = {
            clave: valor for clave, valor in (
                ('fecha_inicio', fecha_inicio), ('fecha_fin', fecha_fin)
            ) if valor
        }
        interna = fabrica.get('/api/estadisticas/', data=parametros)
        force_authenticate(interna, user=request.user)
        respuesta = EstadisticasDashboardAPIView.as_view()(interna)
        if respuesta.status_code != 200:
            detalle = respuesta.data.get('error', 'No se pudieron obtener las estadísticas.')
            pdf_error = generar_pdf_error(
                f"ERROR al generar reporte:\n{detalle}", config, datos_emision
            )
            return HttpResponse(pdf_error, content_type='application/pdf', status=respuesta.status_code)
        config = ConfiguracionSistema.get_solo()
        pdf_bytes = generar_reporte_estrategico_pdf(
            respuesta.data, config, datos_emision, fecha_inicio, fecha_fin
        )
        response = HttpResponse(pdf_bytes, content_type='application/pdf')
        response['Content-Disposition'] = (
            f'attachment; filename="Reporte_Estrategico_{fecha_inicio}_al_{fecha_fin}.pdf"'
        )
        return response
    except Exception as e:
        traceback.print_exc()
        pdf_error = generar_pdf_error(f"ERROR al generar reporte:\n{str(e)}", config, datos_emision)
        return HttpResponse(pdf_error, content_type='application/pdf', status=500)

def retorno_mercadopago(request):
    """
    Ataja la redirección HTTPS de Mercado Pago, captura los parámetros,
    ejecuta el fallback síncrono para asegurar el procesamiento del pago
    y redirige al frontend conservando la info para que Vue muestre el cartelito.
    """
    from django.conf import settings
    from .models import PedidoWeb
    external_reference = request.GET.get('external_reference', '')
    payment_id = request.GET.get('payment_id') or request.GET.get('collection_id')
    collection_status = request.GET.get('collection_status') or request.GET.get('status')

    # 🔥 FALLBACK SÍNCRONO: Si el cliente retorna con éxito de MP, asegurar procesamiento
    if payment_id and collection_status == 'approved':
        try:
            print(f"🔄 [Retorno MP Fallback] Procesando payment_id {payment_id} (Ref: {external_reference})")
            procesar_pago_aprobado_mp(payment_id)
        except Exception as e:
            print(f"⚠️ Error en fallback síncrono de retorno MP: {e}")
    elif external_reference and collection_status == 'approved':
        try:
            from .mercadopago_service import MercadoPagoService
            mp_service = MercadoPagoService()
            search_res = mp_service.sdk.payment().search({'external_reference': external_reference})
            if search_res.get('status') == 200:
                for p in search_res.get('response', {}).get('results', []):
                    if p.get('status') == 'approved':
                        procesar_pago_aprobado_mp(p.get('id'))
        except Exception as e:
            print(f"⚠️ Error buscando pago por external_reference en retorno: {e}")

    if external_reference.startswith('PEDIDO_'):
        pedido_id = external_reference.split('_')[1]
        pedido = PedidoWeb.objects.filter(id=pedido_id).first()
        # Usa el origen donde se creó el pedido para mantener el token de auth
        frontend_url = pedido.frontend_origen if pedido and pedido.frontend_origen else settings.FRONTEND_URL
        url_frontend = f"{frontend_url}/client/mis-pedidos?pago_exitoso=true&pedido_id={pedido_id}&payment_id={payment_id or ''}"
    else:
        frontend_url = settings.FRONTEND_URL
        turno_id = external_reference.replace('TURNO_', '') if external_reference.startswith('TURNO_') else ''
        url_frontend = f"{frontend_url}/cliente/historial?pago_exitoso=true&turno_id={turno_id}"
        
    return redirect(url_frontend)

@api_view(['GET', 'POST'])
@permission_classes([IsAuthenticated])
def api_notificaciones(request):
    from usuarios.models import Notificacion

    if request.method == 'GET':
        # 🔥 EL CAMBIO ESTÁ ACÁ: Sacamos el .filter(leida=False) para que traiga TODAS
        # Traemos las últimas 15 notificaciones (leídas y no leídas)
        notifs = Notificacion.objects.all().order_by('-fecha_creacion')[:15]
        data = []
        for n in notifs:
            diff = now() - n.fecha_creacion
            minutos = int(diff.total_seconds() / 60)
            if minutos < 60:
                tiempo = f"Hace {minutos} min" if minutos > 0 else "Justo ahora"
            elif minutos < 1440:
                tiempo = f"Hace {minutos // 60} horas"
            else:
                tiempo = f"Hace {minutos // 1440} días"

            data.append({
                'id': n.id,
                'tipo': n.tipo,
                'mensaje': n.mensaje,
                'link': n.link,
                'leida': n.leida,
                'tiempo_hace': tiempo
            })
        return Response(data)

    elif request.method == 'POST':
        # Marcar como leídas
        marcar_todas = request.data.get('marcar_todas', False)
        notif_id = request.data.get('id')
        
        if marcar_todas:
            Notificacion.objects.filter(leida=False).update(leida=True)
        elif notif_id:
            Notificacion.objects.filter(id=notif_id).update(leida=True)
            
        return Response({'status': 'ok'})