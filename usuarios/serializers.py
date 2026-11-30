# usuarios/serializers.py
from rest_framework import serializers, viewsets
from django.db import transaction
from decimal import Decimal
from django.shortcuts import get_object_or_404
import json
from .models import *

# ----------------------------------------------------------------------
# SERIALIZADOR DE LOGIN
# ----------------------------------------------------------------------
class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(
        required=True,
        error_messages={'required': 'El email o nombre de usuario es obligatorio.'}
    )
    password = serializers.CharField(
        style={'input_type': 'password'}, 
        write_only=True,
        required=True,
        error_messages={'required': 'La contraseña es obligatoria.'}
    )
    
    def validate(self, data):
        return data

# ----------------------------------------------------------------------
# USUARIO
# ----------------------------------------------------------------------
class UsuarioSerializer(serializers.ModelSerializer):
    class Meta:
        model = Usuario
        fields = ['id', 'nombre', 'apellido', 'dni', 'telefono', 'correo', 'rol', 'estado', 'fecha_creacion']

# ----------------------------------------------------------------------
# SERVICIO Y CATEGORIAS
# ----------------------------------------------------------------------
class ServicioSerializer(serializers.ModelSerializer):
    # Para MOSTRAR el nombre (Lectura)
    categoria_nombre = serializers.CharField(source='categoria.nombre', read_only=True)
    
    # Para GUARDAR el ID (Escritura) - Esto arregla el error al editar categorías
    categoria = serializers.PrimaryKeyRelatedField(
        queryset=CategoriaServicio.objects.all(),
        required=False,
        allow_null=True
    )
    
    # ✅ CORREGIDO: Se quitó read_only=True. Ahora permite guardar el dato.
    porcentaje_comision = serializers.DecimalField(
        max_digits=5, 
        decimal_places=2, 
        default=0.00,
        required=False
    )
    
    # Para que el switch de activo/inactivo funcione bien
    activo = serializers.BooleanField(required=False, default=True)

    class Meta:
        model = Servicio
        fields = [
            'id', 'nombre', 'precio', 'duracion', 
            'categoria', 'categoria_nombre', 
            'porcentaje_comision', 'activo', 'descripcion'
        ]

class CategoriaServicioSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoriaServicio
        fields = ['id', 'nombre', 'descripcion', 'activo']


class TurnoSerializer(serializers.ModelSerializer):
    cliente = UsuarioSerializer(read_only=True)
    peluquero = UsuarioSerializer(read_only=True)
    servicios = ServicioSerializer(many=True, read_only=True)
    cliente_nombre = serializers.CharField(source='cliente.nombre', read_only=True)
    cliente_apellido = serializers.CharField(source='cliente.apellido', read_only=True)
    peluquero_nombre = serializers.CharField(source='peluquero.nombre', read_only=True)
    
    # 🔥 NUEVO: Campo para recibir el ID de la silla al crear/editar
    silla_id = serializers.PrimaryKeyRelatedField(
        source='silla',                # se asigna al campo 'silla' del modelo
        queryset=Silla.objects.all(),
        allow_null=True,
        required=False
    )
    silla_nombre = serializers.CharField(source='silla.nombre', read_only=True, allow_null=True)

    precio_total = serializers.SerializerMethodField()
    info_descuento = serializers.SerializerMethodField()
    saldo_pendiente = serializers.SerializerMethodField()
    saldo_a_favor = serializers.SerializerMethodField()

    class Meta:
        model = Turno
        fields = [
            'id', 'fecha', 'hora', 'estado', 'canal', 'tipo_pago', 'medio_pago',
            'monto_total', 'monto_seña', 'duracion_total', 'precio_total',
            'saldo_a_favor',
            'oferta_activa', 'reembolsado', 'reembolso_estado',
            'mp_payment_id', 'mp_refund_id', 'nro_transaccion', 'motivo_cancelacion',
            'obs_cancelacion', 'cliente', 'cliente_nombre', 'cliente_apellido',
            'peluquero', 'peluquero_nombre', 'servicios',
            'codigo_transaccion', 'entidad_pago', 'info_descuento',
            'silla', 'silla_nombre', 'silla_id',
            'medio_pago_restante', 'entidad_pago_restante', 'codigo_transaccion_restante',
            'saldo_pendiente', 'mp_payment_id_saldo',
            'reembolso_alias', 'reembolso_titular', 'reembolso_id_transaccion'
        ]
        extra_kwargs = {
            'silla': {'read_only': True}  # El campo original del modelo lo dejamos solo lectura
        }

    def get_precio_total(self, obj):
        if obj.monto_total and obj.monto_total > 0:
            return obj.monto_total
        return sum(s.precio for s in obj.servicios.all())

    def get_info_descuento(self, obj):
        try:
            promo = obj.promo_usada.first()
            if promo:
                return {
                    'tipo': 'FIDELIZACION',
                    'texto': 'Cliente Recuperado',
                    'porcentaje': promo.descuento_porcentaje
                }
        except Exception:
            pass
        return None

    def get_saldo_pendiente(self, obj):
        # Fuente única de verdad: Turno.calcular_saldo_pendiente()
        return obj.calcular_saldo_pendiente()

    def get_saldo_a_favor(self, obj):
        return float(obj.obtener_saldo_a_favor())
# ----------------------------------------------------------------------
# CATEGORIAS DE PRODUCTOS
# ----------------------------------------------------------------------
class CategoriaProductoSerializer(serializers.ModelSerializer):
    class Meta:
        model = CategoriaProducto
        fields = ['id', 'nombre', 'descripcion', 'activo']

# ----------------------------------------------------------------------
# CATALOGO DE PRODUCTOS
# ---------------------------------------------------------------------
class ProductoCatalogoSerializer(serializers.ModelSerializer):
    marca_nombre = serializers.CharField(source='marca.nombre', read_only=True, default="Genérico")
    categoria_nombre = serializers.CharField(source='categoria.nombre', read_only=True, default="General")

    class Meta:
        model = Producto
        fields = ['id', 'nombre', 'marca_nombre', 'categoria', 'categoria_nombre', 'descripcion', 'precio', 'imagen', 'stock_actual']


# ----------------------------------------------------------------------
# SERIALIZER DE PERMISOS
# ----------------------------------------------------------------------
class PermisoSerializer(serializers.ModelSerializer):
    class Meta:
        model = Permiso
        fields = '__all__'

# ----------------------------------------------------------------------
# SERIALIZER DE ROLES
# ----------------------------------------------------------------------
class RolSerializer(serializers.ModelSerializer):
    # 1. Para LEER (GET): Muestra el objeto completo del permiso
    permisos = PermisoSerializer(many=True, read_only=True)
    
    # 2. Para ESCRIBIR (POST/PUT): Recibe solo los IDs
    permisos_ids = serializers.PrimaryKeyRelatedField(
        queryset=Permiso.objects.all(), 
        many=True, 
        write_only=True, 
        required=False
    )

    class Meta:
        model = Rol
        fields = ['id', 'nombre', 'descripcion', 'activo', 'permisos', 'permisos_ids']

    def create(self, validated_data):
        # Sacamos los IDs de la data validada
        permisos = validated_data.pop('permisos_ids', [])
        
        # Creamos el Rol
        rol = Rol.objects.create(**validated_data)
        
        # Asignamos los permisos (Many-to-Many)
        rol.permisos.set(permisos)
        return rol

    def update(self, instance, validated_data):
        # Sacamos los IDs (si no vienen, es None)
        permisos = validated_data.pop('permisos_ids', None)
        
        # Actualizamos los campos normales (nombre, descripcion, activo)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        
        # Solo actualizamos los permisos si se enviaron en la petición
        if permisos is not None:
            instance.permisos.set(permisos)
            
        return instance

# ----------------------------------------------------------------------
# PROVEEDOR
# ----------------------------------------------------------------------
class ProveedorSerializer(serializers.ModelSerializer):
    # Lectura de nombres para el listado
    categorias_nombres = serializers.StringRelatedField(
        many=True, 
        source='categorias',
        read_only=True
    )
    
    # Manejo de IDs para los Checkboxes (Escritura y Lectura)
    categorias = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=CategoriaProducto.objects.all(),
        required=False
    )

    productos = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Producto.objects.all(),
        required=False
    )

    class Meta:
        model = Proveedor
        fields = [
            'id', 'nombre', 'cuit', 'contacto', 'telefono', 'email', 'direccion', 
            'estado', 'fecha_creacion', 'categorias_nombres', 'categorias', 
            'productos'
            # 'productos_especificos' # <--- DESCOMENTÁ ESTO SOLO SI YA LO AGREGASTE AL MODELO Y MIGRÁSTE
        ]
        
        read_only_fields = [
            'fecha_creacion', 
            'categorias_nombres'
        ]

    def create(self, validated_data):
        categorias_data = validated_data.pop('categorias', [])
        productos_data = validated_data.pop('productos', [])
        proveedor = Proveedor.objects.create(**validated_data)
        proveedor.categorias.set(categorias_data)
        proveedor.productos.set(productos_data)
        return proveedor

    def update(self, instance, validated_data):
        # Extraemos las relaciones ManyToMany
        categorias_data = validated_data.pop('categorias', None)
        productos_data = validated_data.pop('productos', None)
        
        # Actualizamos campos normales
        instance = super().update(instance, validated_data)
        
        # Actualizamos relaciones
        if categorias_data is not None:
            instance.categorias.set(categorias_data)
        if productos_data is not None:
            instance.productos.set(productos_data)
            
        return instance


class ProductoSerializer(serializers.ModelSerializer):
    codigo = serializers.CharField(read_only=True)
    
    # ✅ PRECIO: Decimal
    precio = serializers.DecimalField(
        max_digits=10, 
        decimal_places=2,
        required=True,
        min_value=Decimal('0.01')
    )
    
    # ======= CATEGORÍA =======
    categoria_id = serializers.IntegerField(source='categoria.id', read_only=True) 
    categoria_nombre = serializers.CharField(source='categoria.nombre', read_only=True)
    categoria = serializers.PrimaryKeyRelatedField(
        queryset=CategoriaProducto.objects.all(),
        required=True
    )

    # ======= MARCA =======
    marca_id = serializers.IntegerField(source='marca.id', read_only=True)
    marca_nombre = serializers.CharField(source='marca.nombre', read_only=True)
    marca = serializers.PrimaryKeyRelatedField(
        queryset=Marca.objects.all(),
        required=True
    )

    # ======= ESTADO =======
    estado = serializers.CharField(
        max_length=10, 
        required=False,
        default='ACTIVO'
    )

    # ======= CONFIGURACIÓN DE STOCK =======
    stock_actual = serializers.IntegerField(required=True, min_value=0)
    stock_minimo = serializers.IntegerField(required=False, default=5, min_value=0)
    lote_reposicion = serializers.IntegerField(required=False, default=1, min_value=1)

    # ======= PROVEEDORES =======
    proveedores = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Proveedor.objects.all(),
        required=False,
        allow_empty=True
    )

    proveedores_nombres = serializers.SerializerMethodField()

    # ======= IMAGEN (OPCIONAL) =======
    # Agregamos esto para que el serializer sepa manejar el archivo
    imagen = serializers.ImageField(required=False, allow_null=True)

    class Meta:
        model = Producto
        fields = [
            'id',
            'nombre',
            'precio',
            'codigo',
            'descripcion',
            'estado',
            'stock_actual',
            'stock_minimo',
            'lote_reposicion',
            'categoria',
            'categoria_id',
            'categoria_nombre',
            'marca',
            'marca_id',
            'marca_nombre',
            'proveedores',
            'proveedores_nombres',
            'imagen',  # <--- 🛑 ESTO FALTABA. SI NO ESTÁ ACÁ, DJANGO LA IGNORA.
        ]
        extra_kwargs = {
            'estado': {'required': False, 'default': 'ACTIVO'}
        }

    def get_proveedores_nombres(self, obj):
        return [p.nombre for p in obj.proveedores.all()]

    def create(self, validated_data):
        proveedores_data = validated_data.pop('proveedores', [])
        producto = Producto.objects.create(**validated_data)
        if proveedores_data:
            producto.proveedores.set(proveedores_data)
        return producto
        
    def update(self, instance, validated_data):
        if 'proveedores' in validated_data:
            proveedores_data = validated_data.pop('proveedores')
            instance.proveedores.set(proveedores_data)
        return super().update(instance, validated_data)
# ----------------------------------------------------------------------
# DETALLEVENTA Y VENTA
# ----------------------------------------------------------------------
class DetalleVentaSerializer(serializers.ModelSerializer):
    producto = serializers.PrimaryKeyRelatedField(
        queryset=Producto.objects.all(), 
        required=False, 
        allow_null=True
    )
    producto_nombre = serializers.CharField(source='producto.nombre', read_only=True)
    servicio_nombre = serializers.CharField(source='servicio.nombre', read_only=True)
    servicio = serializers.PrimaryKeyRelatedField(queryset=Servicio.objects.all(), required=False, allow_null=True)
    turno = serializers.PrimaryKeyRelatedField(queryset=Turno.objects.all(), required=False, allow_null=True)

    class Meta:
        model = DetalleVenta
        fields = [
            'id', 'venta', 'producto', 'producto_nombre',
            'servicio', 'servicio_nombre', 'turno',
            'cantidad', 'precio_unitario', 'subtotal'
        ]
        read_only_fields = ['venta']

class VentaSerializer(serializers.ModelSerializer):
    cliente = serializers.PrimaryKeyRelatedField(
        queryset=Usuario.objects.all(),
        required=False,     
        allow_null=True     
    ) 
    detalles = DetalleVentaSerializer(many=True)
    cliente_nombre = serializers.CharField(source='cliente.nombre', read_only=True)
    cliente_apellido = serializers.CharField(source='cliente.apellido', read_only=True) # Agregué apellido por si las dudas
    usuario_nombre = serializers.CharField(source='usuario.nombre', read_only=True)

    usuario = serializers.PrimaryKeyRelatedField(
        queryset=Usuario.objects.all(),
        required=True
    )
    
    medio_pago = serializers.PrimaryKeyRelatedField(
        queryset=MetodoPago.objects.filter(activo=True),
        required=True
    )
    medio_pago_nombre = serializers.CharField(source='medio_pago.nombre', read_only=True)
    
    medio_pago_tipo = serializers.SerializerMethodField()

    class Meta:
        model = Venta
        fields = [
            'id', 'cliente', 'cliente_nombre', 'cliente_apellido',
            'usuario', 'usuario_nombre',
            'fecha', 'total', 'anulada', 'tipo', 
            'medio_pago', 'medio_pago_nombre', 'medio_pago_tipo',
            'entidad_pago',       
            'codigo_transaccion', 
            'nro_transaccion',    
            'mp_payment_id',      
            'detalles', 'motivo_anulacion', 'fecha_anulacion' 
        ]

    def get_medio_pago_tipo(self, obj):
        if obj.medio_pago:
            return obj.medio_pago.tipo
        return 'SIN_METODO'

    @transaction.atomic
    def create(self, validated_data):
        detalles_data = validated_data.pop('detalles')
        
        # Validación de stock
        for detalle in detalles_data:
            producto = detalle.get('producto')
            if producto:
                if producto.stock_actual < detalle['cantidad']:
                    raise serializers.ValidationError({
                        'detalles': f"Stock insuficiente para {producto.nombre}. Disponible: {producto.stock_actual}, Solicitado: {detalle['cantidad']}."
                    })
        
        # Crear venta (validated_data ya incluye entidad_pago y codigo_transaccion si vienen en el request)
        venta = Venta.objects.create(**validated_data)

        # Crear detalles
        for detalle in detalles_data:
            producto = detalle.get('producto')
            servicio = detalle.get('servicio')
            turno = detalle.get('turno')
            
            subtotal = detalle.get('subtotal', detalle['cantidad'] * detalle['precio_unitario'])
            
            DetalleVenta.objects.create(
                venta=venta,
                producto=producto,
                servicio=servicio,
                turno=turno,
                cantidad=detalle['cantidad'],
                precio_unitario=detalle['precio_unitario'],
                subtotal=subtotal
            )

            if producto:
                producto.stock_actual -= detalle['cantidad']
                producto.save()

        # Recalcular total desde los detalles
        from django.db.models import Sum
        total_real = venta.detalles.aggregate(total=Sum('subtotal'))['total'] or 0
        venta.total = total_real
        venta.save()

        return venta

class VentaUpdateSerializer(serializers.ModelSerializer):
    detalles = DetalleVentaSerializer(many=True)
    
    class Meta:
        model = Venta
        fields = [
            'id', 'cliente', 'usuario', 'total', 'anulada', 'tipo', 
            'medio_pago', 'detalles'
        ]
        read_only_fields = ('fecha', 'usuario')

    @transaction.atomic
    def update(self, instance, validated_data):
        detalles_data = validated_data.pop('detalles', [])
        
        # Actualizar campos principales
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        
        # Restaurar stock de los detalles antiguos
        for detalle_antiguo in instance.detalles.all():
            if detalle_antiguo.producto:
                detalle_antiguo.producto.stock_actual += detalle_antiguo.cantidad
                detalle_antiguo.producto.save()
        
        # Eliminar detalles antiguos
        instance.detalles.all().delete()
        
        # Crear nuevos detalles y validar stock
        for detalle_data in detalles_data:
            producto = detalle_data.get('producto')
            if producto:
                if producto.stock_actual < detalle_data['cantidad']:
                    raise serializers.ValidationError({
                        'detalles': f"Stock insuficiente para {producto.nombre}. Disponible: {producto.stock_actual}, Solicitado: {detalle_data['cantidad']}."
                    })
        
        # Crear nuevos detalles
        for detalle_data in detalles_data:
            producto = detalle_data.get('producto')
            servicio = detalle_data.get('servicio')
            turno = detalle_data.get('turno')
            
            subtotal = detalle_data.get('subtotal', detalle_data['cantidad'] * detalle_data['precio_unitario'])
            
            DetalleVenta.objects.create(
                venta=instance,
                producto=producto,
                servicio=servicio,
                turno=turno,
                cantidad=detalle_data['cantidad'],
                precio_unitario=detalle_data['precio_unitario'],
                subtotal=subtotal
            )

            if producto:
                producto.stock_actual -= detalle_data['cantidad']
                producto.save()

        # Recalcular total
        from django.db.models import Sum
        instance.total = instance.detalles.aggregate(total=Sum('subtotal'))['total'] or 0
        instance.save()

        return instance

# ----------------------------------------------------------------------
# MÉTODO DE PAGO (NUEVO)
# ----------------------------------------------------------------------
class MetodoPagoSerializer(serializers.ModelSerializer):
    class Meta:
        model = MetodoPago
        fields = ['id', 'nombre', 'descripcion', 'tipo', 'requiere_confirmacion']


# ----------------------------------------------------------------------
# PEDIDOS
# ----------------------------------------------------------------------
class DetallePedidoSerializer(serializers.ModelSerializer):
    producto_nombre = serializers.ReadOnlyField(source='producto.nombre')
    producto_codigo = serializers.CharField(source='producto.codigo', read_only=True)
    producto_stock_actual = serializers.IntegerField(source='producto.stock_actual', read_only=True)
    porcentaje_recibido = serializers.SerializerMethodField()

    class Meta:
        model = DetallePedido
        fields = [
            'id',
            'producto',
            'producto_nombre',
            'producto_codigo',
            'producto_stock_actual',
            'cantidad',
            'cantidad_recibida',
            'precio_propuesto',      
            'precio_unitario',       
            'subtotal',
            'porcentaje_recibido'
        ]
        # 'producto' NO debe estar en read_only_fields para poder crear
        read_only_fields = ['subtotal', 'producto_nombre', 'producto_codigo']

    def get_porcentaje_recibido(self, obj):
        return obj.porcentaje_recibido()


class PedidoSerializer(serializers.ModelSerializer):
    proveedor_nombre = serializers.ReadOnlyField(source='proveedor.nombre')
    proveedor_contacto = serializers.CharField(source='proveedor.contacto', read_only=True)
    usuario_creador_nombre = serializers.CharField(source='usuario_creador.nombre', read_only=True)
    
    # ⚠️ CORRECCIÓN CLAVE: Quitamos 'read_only=True' para que acepte datos al crear
    detalles = DetallePedidoSerializer(many=True)

    # Campos calculados
    total_calculado = serializers.SerializerMethodField()
    puede_cancelar = serializers.SerializerMethodField()
    puede_completar = serializers.SerializerMethodField()
    cantidad_productos = serializers.SerializerMethodField()
    tiene_precios_pendientes = serializers.SerializerMethodField()

    class Meta:
        model = Pedido
        fields = [
            'id',
            'proveedor',
            'proveedor_nombre',
            'proveedor_contacto',
            'fecha_pedido',
            'fecha_esperada_recepcion',
            'fecha_recepcion',
            'estado',
            'observaciones',
            'total',
            'usuario_creador',
            'usuario_creador_nombre',
            'fecha_creacion',
            'fecha_modificacion',
            'detalles',
            'total_calculado',
            'puede_cancelar',
            'puede_completar',
            'cantidad_productos',
            'tiene_precios_pendientes'
        ]
        read_only_fields = [
            'fecha_pedido',
            'fecha_creacion',
            'fecha_modificacion',
            'usuario_creador',
            'total',
            'total_calculado'
        ]

    def get_total_calculado(self, obj):
        # Protección contra el Error 500 si la validación falla
        if isinstance(obj, dict): return 0
        return obj.calcular_total()

    def get_puede_cancelar(self, obj):
        if isinstance(obj, dict): return False
        return obj.puede_ser_cancelado()

    def get_puede_completar(self, obj):
        if isinstance(obj, dict): return False
        return obj.puede_ser_completado()

    def get_cantidad_productos(self, obj):
        if isinstance(obj, dict): return 0
        return obj.detalles.count()

    def get_tiene_precios_pendientes(self, obj):
        if isinstance(obj, dict): return False
        return obj.detalles.filter(precio_unitario__isnull=True).exists()

    @transaction.atomic
    def create(self, validated_data):
        detalles_data = validated_data.pop('detalles', [])

        # Validar que haya productos
        if not detalles_data:
            raise serializers.ValidationError({'detalles': 'El pedido debe tener al menos un producto.'})

        # Asignar usuario creador por defecto (Tu lógica original)
        if 'usuario_creador' not in validated_data or not validated_data['usuario_creador']:
            usuario_default = Usuario.objects.filter(estado='ACTIVO').first()
            if not usuario_default:
                # Fallback seguro para desarrollo
                pass 
            # Si ya viene en validated_data desde la view, genial.

        # Crear pedido
        pedido = Pedido.objects.create(**validated_data)

        # Crear detalles del pedido
        for detalle_data in detalles_data:
            DetallePedido.objects.create(pedido=pedido, **detalle_data)

        # Actualizar total del pedido
        pedido.total = pedido.calcular_total()
        pedido.save()

        return pedido

class PedidoRecepcionSerializer(serializers.ModelSerializer):
    """Serializer específico para recepción de pedidos"""
    detalles_recepcion = DetallePedidoSerializer(many=True, source='detalles')

    class Meta:
        model = Pedido
        fields = ['id', 'estado', 'detalles_recepcion']
        read_only_fields = ['estado']

    @transaction.atomic
    def update(self, instance, validated_data):
        detalles_data = validated_data.pop('detalles', [])
        
        # Actualizar cantidades recibidas
        for detalle_data in detalles_data:
            detalle_id = detalle_data.get('id')
            cantidad_recibida = detalle_data.get('cantidad_recibida', 0)
            
            try:
                detalle = DetallePedido.objects.get(id=detalle_id, pedido=instance)
                detalle.cantidad_recibida = cantidad_recibida
                detalle.save()
                
            except DetallePedido.DoesNotExist:
                raise serializers.ValidationError({
                    'detalles': f'Detalle de pedido con ID {detalle_id} no encontrado.'
                })
        
        # Procesar recepción del pedido
        instance.completar_pedido()  # ✅ CAMBIÉ POR EL NUEVO MÉTODO
        
        return instance


class PedidoBusquedaSerializer(serializers.ModelSerializer):
    """Serializer para búsqueda de pedidos - VERSIÓN CORREGIDA"""
    proveedor_nombre = serializers.CharField(source='proveedor.nombre', read_only=True)
    proveedor_contacto = serializers.CharField(source='proveedor.contacto', read_only=True)
    usuario_creador_nombre = serializers.CharField(source='usuario_creador.nombre', read_only=True)
    cantidad_productos = serializers.SerializerMethodField()
    total_calculado = serializers.SerializerMethodField()
    puede_cancelar = serializers.SerializerMethodField()
    puede_completar = serializers.SerializerMethodField()  # ✅ CAMBIÉ EL NOMBRE
    
    # Incluir los detalles del pedido
    detalles = DetallePedidoSerializer(many=True, read_only=True)

    class Meta:
        model = Pedido
        fields = [
            'id', 'proveedor_nombre', 'proveedor_contacto', 'fecha_pedido', 'estado', 
            'total', 'usuario_creador_nombre', 'cantidad_productos', 'total_calculado',
            'puede_cancelar', 'puede_completar', 'observaciones', 'detalles'  # ✅ CAMBIÉ EL NOMBRE
        ]

    def get_cantidad_productos(self, obj):
        return obj.detalles.count()

    def get_total_calculado(self, obj):
        return obj.calcular_total()

    def get_puede_cancelar(self, obj):
        return obj.puede_ser_cancelado()

    def get_puede_completar(self, obj):  # ✅ CAMBIÉ EL NOMBRE Y MÉTODO
        return obj.puede_ser_completado()

class DetallePedidoWebSerializer(serializers.ModelSerializer):
    nombre_producto = serializers.ReadOnlyField(source='producto.nombre')
    
    class Meta:
        model = DetallePedidoWeb
        fields = ['id', 'producto', 'nombre_producto', 'cantidad', 'precio_unitario', 'subtotal']
        # ✅ FIX: El precio lo pone el back, no lo pide al front (Evita el Error 400)
        read_only_fields = ['precio_unitario']

class PedidoWebSerializer(serializers.ModelSerializer):
    detalles = DetallePedidoWebSerializer(many=True)
    estado_display = serializers.CharField(source='get_estado_display', read_only=True)
    cliente_nombre = serializers.SerializerMethodField()
    cliente_email = serializers.CharField(source='cliente.correo', read_only=True)

    class Meta:
        model = PedidoWeb
        fields = [
            'id', 'cliente', 'cliente_nombre', 'cliente_email', 
            'fecha_creacion', 'estado', 'estado_display', 
            'tipo_entrega', 'direccion_envio', 'costo_envio', 
            'total', 'detalles',
            'datos_entrega_interna',
            'tiempo_estimado_minutos',
            'mp_payment_id',
            'motivo_cancelacion',
            'obs_cancelacion',
            'solicitud_cancelacion_motivo', 'solicitud_cancelacion_fecha',
            'solicitud_cancelacion_usuario', 'estado_antes_solicitud',
            'solicitud_resuelta_fecha', 'solicitud_resuelta_por', 'solicitud_resuelta_estado',
            'incidencia_motivo', 'incidencia_fecha', 'incidencia_usuario',
            'reembolso_estado', 'reembolso_mp_id', 'reembolso_fecha',
            'reembolso_monto', 'reembolso_error',
            'stock_devuelto', 'stock_devuelto_fecha', 'stock_devuelto_por',
            'latitud_entrega', 'longitud_entrega',
            'calle_entrega', 'altura_entrega',
            'ciudad_entrega', 'provincia_entrega',
            'observaciones_entrega',
            'frontend_origen',
        ]
        read_only_fields = [
            'cliente', 'fecha_creacion', 'estado', 'total', 'mp_payment_id',
            'motivo_cancelacion', 'obs_cancelacion',
            'solicitud_cancelacion_motivo', 'solicitud_cancelacion_fecha',
            'solicitud_cancelacion_usuario', 'estado_antes_solicitud',
            'solicitud_resuelta_fecha', 'solicitud_resuelta_por', 'solicitud_resuelta_estado',
            'incidencia_motivo', 'incidencia_fecha', 'incidencia_usuario',
            'reembolso_estado', 'reembolso_mp_id', 'reembolso_fecha',
            'reembolso_monto', 'reembolso_error',
            'stock_devuelto', 'stock_devuelto_fecha', 'stock_devuelto_por',
            'frontend_origen',
        ]

    def get_cliente_nombre(self, obj):
        if obj.cliente:
            nombre = f"{obj.cliente.nombre} {obj.cliente.apellido}".strip()
            return nombre if nombre else obj.cliente.username
        return "Cliente Desconocido"

    def create(self, validated_data):
        detalles_data = validated_data.pop('detalles')
        
        with transaction.atomic():
            total_acumulado = 0
            productos_actualizados = []

            for detalle_data in detalles_data:
                producto = detalle_data['producto']
                cantidad = detalle_data['cantidad']
                producto_db = Producto.objects.select_for_update().get(pk=producto.pk)

                if producto_db.stock_actual < cantidad:
                    raise serializers.ValidationError(f"Stock insuficiente para {producto_db.nombre}.")

                producto_db.stock_actual -= cantidad
                producto_db.save()

                total_acumulado += (producto_db.precio * cantidad)
                productos_actualizados.append((producto_db, cantidad))

            validated_data['total'] = total_acumulado + validated_data.get('costo_envio', 0)
            pedido = PedidoWeb.objects.create(**validated_data)

            for producto_db, cantidad in productos_actualizados:
                DetallePedidoWeb.objects.create(
                    pedido=pedido,
                    producto=producto_db,
                    cantidad=cantidad,
                    precio_unitario=producto_db.precio
                )

            return pedido
# ----------------------------------------------------------------------
# LISTAS DE PRECIOS DE PROVEEDORES
# ----------------------------------------------------------------------
class ListaPrecioProveedorSerializer(serializers.ModelSerializer):
    proveedor_nombre = serializers.CharField(source='proveedor.nombre', read_only=True)
    producto_nombre = serializers.CharField(source='producto.nombre', read_only=True)
    producto_codigo = serializers.CharField(source='producto.codigo', read_only=True)
    precio_venta_actual = serializers.DecimalField(
        source='producto.precio',
        max_digits=10,
        decimal_places=2,
        read_only=True
    )
    precio_sugerido_venta = serializers.DecimalField(
        max_digits=10, 
        decimal_places=2, 
        read_only=True
    )
    
    class Meta:
        model = ListaPrecioProveedor
        fields = '__all__'
    

class HistorialPreciosSerializer(serializers.ModelSerializer):
    lista_precio_info = serializers.CharField(source='lista_precio.__str__', read_only=True)
    usuario_nombre = serializers.CharField(source='usuario.nombre', read_only=True)

    class Meta:
        model = HistorialPrecios
        fields = [
            'id', 'lista_precio', 'lista_precio_info', 'precio_anterior', 'precio_nuevo',
            'margen_anterior', 'margen_nuevo', 'usuario', 'usuario_nombre', 
            'fecha_cambio', 'motivo'
        ]
        read_only_fields = ['fecha_cambio']


class PrecioSugeridoSerializer(serializers.Serializer):
    producto_id = serializers.IntegerField()
    proveedor_id = serializers.IntegerField()
    cantidad = serializers.IntegerField(min_value=1)


class ActualizarListaPreciosSerializer(serializers.Serializer):
    proveedor_id = serializers.IntegerField()
    precios = serializers.ListField(
        child=serializers.DictField()
    )

# ================================
# SERIALIZERS REOFERTA AUTOMÁTICA
# ================================

class InteresTurnoLiberadoSerializer(serializers.ModelSerializer):
    cliente_nombre = serializers.CharField(source='cliente.nombre', read_only=True)
    cliente_correo = serializers.CharField(source='cliente.correo', read_only=True)
    servicio_nombre = serializers.CharField(source='servicio.nombre', read_only=True)
    peluquero_nombre = serializers.CharField(source='peluquero.nombre', read_only=True)
    
    class Meta:
        model = InteresTurnoLiberado
        fields = [
            'id', 'cliente', 'cliente_nombre', 'cliente_correo',
            'servicio', 'servicio_nombre', 'peluquero', 'peluquero_nombre',
            'fecha_deseada', 'hora_deseada', 'fecha_registro',
            'notificado', 'fecha_notificacion', 'prioridad',
            'oferta_enviada', 'fecha_oferta_enviada', 'oferta_aceptada',
            'fecha_respuesta', 'descuento_aplicado', 'tiempo_limite_respuesta',
            'orden_notificacion'
        ]

class ConfiguracionReofertaSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfiguracionReoferta
        fields = '__all__'

class MarcaSerializer(serializers.ModelSerializer):
    productos_count = serializers.IntegerField(read_only=True)
    total_proveedores = serializers.IntegerField(read_only=True)
    proveedores_nombres = serializers.ListField(child=serializers.CharField(), read_only=True)
    estado_display = serializers.CharField(source='get_estado_display', read_only=True)

    class Meta:
        model = Marca
        fields = [
            'id',
            'nombre',
            'descripcion',
            'estado',
            'estado_display',
            'productos_count',
            'total_proveedores',
            'proveedores_nombres',
            'fecha_creacion',
        ]

class CotizacionExternaSerializer(serializers.ModelSerializer):
    # Usamos ReadOnlyField para entrar a las relaciones sin fallar
    # cotizacion -> solicitud -> producto -> nombre
    producto_nombre = serializers.ReadOnlyField(source='solicitud.producto.nombre')
    cantidad_requerida = serializers.ReadOnlyField(source='solicitud.cantidad_requerida')
    proveedor_nombre = serializers.ReadOnlyField(source='proveedor.nombre')

    class Meta:
        model = Cotizacion
        fields = [
            'id', 'token', 'producto_nombre', 'cantidad_requerida', 
            'proveedor_nombre', 'precio_ofrecido', 'dias_entrega', 
            'comentarios', 'respondio'
        ]
# ==============================================================================
# EVALUACIÓN DE PRESUPUESTOS (administrador)
# ==============================================================================
class CotizacionDetalleSerializer(serializers.ModelSerializer):
    proveedor_nombre = serializers.CharField(source='proveedor.nombre', read_only=True)
    score = serializers.SerializerMethodField()

    class Meta:
        model = Cotizacion
        fields = [
            'id', 'proveedor', 'proveedor_nombre', 
            'precio_ofrecido', 'dias_entrega', 
            'cantidad_ofertada', 
            'comentarios', 'respondio', 'rechazada', 'score', 'es_la_mejor'
        ]

    def get_score(self, obj):
        if obj.score == float('inf'):
            return None 
        return obj.score

class SolicitudPresupuestoSerializer(serializers.ModelSerializer):
    producto_nombre = serializers.CharField(source='producto.nombre', read_only=True)
    producto_stock = serializers.IntegerField(source='producto.stock_actual', read_only=True)
    cotizaciones = CotizacionDetalleSerializer(many=True, read_only=True)
    
    mejor_opcion_id = serializers.SerializerMethodField()

    class Meta:
        model = SolicitudPresupuesto
        fields = [
            'id', 'producto', 'producto_nombre', 'producto_stock', 
            'cantidad_requerida', 'fecha_creacion', 'estado', 
            'cotizaciones', 'mejor_opcion_id'
        ]

    def get_mejor_opcion_id(self, obj):
        """Devuelve el ID de la cotización con mejor puntaje (score)"""
        candidatas = [c for c in obj.cotizaciones.all() if c.respondio and c.precio_ofrecido and not c.rechazada]
        if not candidatas:
            return None
        # Ordenamos por score (menor es mejor)
        mejor = sorted(candidatas, key=lambda x: x.score)[0]
        return mejor.id

class AuditoriaSerializer(serializers.ModelSerializer):
    usuario_nombre = serializers.SerializerMethodField()
    usuario_apellido = serializers.SerializerMethodField()

    # 🔥 FIX: Usamos un Method Field para hacer la magia de detectar al Super Admin
    usuario_rol = serializers.SerializerMethodField()
    
    usuario_email = serializers.SerializerMethodField()
    
    # ✅ NUEVO: Campos extraídos de 'detalles'
    navegador_info = serializers.SerializerMethodField()
    sistema_operativo = serializers.SerializerMethodField()
    dispositivo_info = serializers.SerializerMethodField()

    # ✅ NUEVOS: Datos v2 de auditoría (módulo, resultado, snapshot, log legible)
    modulo_efectivo = serializers.SerializerMethodField()
    quien = serializers.SerializerMethodField()
    descripcion = serializers.SerializerMethodField()
    antes = serializers.SerializerMethodField()
    despues = serializers.SerializerMethodField()
    campos_modificados = serializers.SerializerMethodField()
    objeto_nombre = serializers.SerializerMethodField()

    # Anotado en el queryset (api_views.AuditoriaViewSet.get_queryset): cantidad de
    # eventos que comparten el mismo id_operacion. 1 = solo este evento → el frontend
    # no ofrece "ver operación". Sin anotación (p. ej. exportación): default 0.
    total_eventos_operacion = serializers.IntegerField(read_only=True, default=0)
    
    class Meta:
        model = Auditoria
        fields = '__all__'

    def _parse_detalles(self, obj):
        detalles = obj.detalles
        if isinstance(detalles, str):
            try:
                detalles = json.loads(detalles)
            except Exception:
                return {}
        return detalles if isinstance(detalles, dict) else {}

    def get_usuario_nombre(self, obj):
        if obj.usuario_nombre:
            return obj.usuario_nombre
        if obj.usuario:
            nombre = f"{obj.usuario.nombre} {obj.usuario.apellido}".strip()
            return nombre or obj.usuario.correo
        return 'Sistema'

    def get_usuario_apellido(self, obj):
        return ''

    def get_usuario_email(self, obj):
        if obj.usuario_email:
            return obj.usuario_email
        if obj.usuario:
            return obj.usuario.correo
        return ''

    def get_usuario_rol(self, obj):
        if not obj.usuario:
            return 'SISTEMA' if obj.resultado == 'SISTEMA' else 'Anónimo'
        if obj.usuario.rol:
            return obj.usuario.rol.nombre.upper()
        if obj.usuario.is_superuser:
            return 'SUPER ADMIN'
        return 'SIN ROL'

    def get_modulo_efectivo(self, obj):
        if obj.modulo:
            return obj.modulo
        from .auditoria_service import modulo_de
        return modulo_de(obj.modelo_afectado, obj.accion)

    def get_quien(self, obj):
        nombre = self.get_usuario_nombre(obj)
        rol = self.get_usuario_rol(obj)
        if obj.usuario is None and obj.resultado == 'SISTEMA':
            return 'SISTEMA'
        if rol and rol not in ('Anónimo', 'SISTEMA'):
            return f"{nombre} ({rol})"
        return nombre

    def _user_agent_de(self, obj):
        ua = obj.user_agent
        if not ua:
            detalles = self._parse_detalles(obj)
            ua = (detalles.get('__meta__') or {}).get('navegador', '')
        return ua

    def get_navegador_info(self, obj):
        ua = self._user_agent_de(obj)
        if not ua:
            return 'Sistema'
        ua_low = str(ua).lower()
        if 'edg/' in ua_low or 'edge' in ua_low: return 'Edge'
        if 'brave' in ua_low: return 'Brave'
        if 'firefox' in ua_low: return 'Firefox'
        if 'chrome' in ua_low: return 'Chrome'
        if 'safari' in ua_low: return 'Safari'
        return str(ua)[:20]

    def get_sistema_operativo(self, obj):
        """Extrae información del sistema operativo desde el User-Agent."""
        ua = self._user_agent_de(obj)
        if not ua:
            return ''
        ua_low = str(ua).lower()
        so = ''
        if 'windows' in ua_low:
            so = 'Windows'
        elif 'mac os' in ua_low or 'macintosh' in ua_low:
            so = 'macOS'
        elif 'android' in ua_low:
            so = 'Android'
        elif 'iphone' in ua_low or 'ipad' in ua_low or 'ios' in ua_low:
            so = 'iOS'
        elif 'linux' in ua_low:
            so = 'Linux'
        if so and 'mobile' in ua_low:
            so += ' (Móvil)'
        return so

    def get_dispositivo_info(self, obj):
        """Información completa del dispositivo"""
        navegador = self.get_navegador_info(obj)
        sistema = self.get_sistema_operativo(obj)
        
        if not navegador and not sistema:
            return f"IP: {obj.ip_address or 'No registrada'}"
        
        if navegador and sistema:
            return f"{navegador} en {sistema} (IP: {obj.ip_address or 'N/A'})"
        
        if navegador:
            return f"{navegador} (IP: {obj.ip_address or 'N/A'})"
        
        return f"{sistema} (IP: {obj.ip_address or 'N/A'})"

    def get_antes(self, obj):
        """Dict campo -> valor anterior (solo para campos modificados)."""
        result = {}
        for clave, info in self._parse_detalles(obj).items():
            if clave == '__meta__' or clave == 'cambios':
                continue
            if isinstance(info, dict) and info.get('tipo') == 'CAMBIO':
                result[clave] = info.get('anterior')
        return result

    def get_despues(self, obj):
        """Dict campo -> valor nuevo (CAMBIO -> nuevo, VALOR -> valor)."""
        result = {}
        for clave, info in self._parse_detalles(obj).items():
            if clave == '__meta__' or clave == 'cambios':
                continue
            if isinstance(info, dict) and info.get('tipo') == 'CAMBIO':
                result[clave] = info.get('nuevo')
            elif isinstance(info, dict) and info.get('tipo') == 'VALOR':
                result[clave] = info.get('valor')
        return result

    def get_campos_modificados(self, obj):
        """Lista de campos que cambiaron en una edición."""
        campos = []
        for clave, info in self._parse_detalles(obj).items():
            if clave == '__meta__' or clave == 'cambios':
                continue
            if isinstance(info, dict) and info.get('tipo') == 'CAMBIO':
                campos.append(clave)
        return campos

    def get_objeto_nombre(self, obj):
        """Nombre/identificador legible del registro afectado cuando puede obtenerse."""
        if not obj.modelo_afectado or not obj.objeto_id:
            return ''
        resolver = {
            'Producto': 'nombre', 'Servicio': 'nombre', 'Proveedor': 'nombre',
            'Marca': 'nombre', 'Rol': 'nombre', 'MetodoPago': 'nombre',
            'CategoriaProducto': 'nombre', 'CategoriaServicio': 'nombre', 'Silla': 'nombre',
            'Usuario': 'str', 'Turno': 'str', 'Venta': 'str', 'Pedido': 'str',
            'PedidoWeb': 'str', 'MovimientoCaja': 'str', 'SesionCaja': 'str',
            'Envio': 'str', 'NotaCredito': 'str', 'Liquidacion': 'str',
            'SolicitudPresupuesto': 'str', 'Cotizacion': 'str', 'Caja': 'nombre',
        }
        campo = resolver.get(obj.modelo_afectado)
        if not campo:
            return ''
        try:
            from django.apps import apps
            modelo = apps.get_model('usuarios', obj.modelo_afectado)
            instancia = modelo.objects.filter(pk=obj.objeto_id).first()
            if instancia is None:
                return 'Registro eliminado'
            if campo == 'str':
                return str(instancia)
            valor = getattr(instancia, campo, None)
            return str(valor) if valor else str(instancia)
        except Exception:
            return ''

    DESCRIPCION_ACCION = {
        'CREAR': 'creó', 'EDITAR': 'modificó', 'ELIMINAR': 'eliminó',
        'LOGIN': 'inició sesión', 'LOGOUT': 'cerró sesión',
        'LOGIN_GOOGLE': 'inició sesión con Google',
        'LOGIN_FALLIDO': 'intentó iniciar sesión (credenciales inválidas)',
        'CAMBIO_PASSWORD': 'cambió la contraseña de',
        'ANULAR_VENTA': 'anuló la venta', 'CANCELAR': 'canceló el turno',
        'AJUSTE_STOCK': 'ajustó el stock de', 'APERTURA_CAJA': 'abrió la caja',
        'CIERRE_CAJA': 'cerró la caja', 'INGRESO_VENTA': 'registró un ingreso por venta',
        'INGRESO_TURNO': 'registró un ingreso por turno',
        'INGRESO_MANUAL': 'registró un ingreso manual',
        'EGRESO_MANUAL': 'registró un egreso',
        'COBRO_RESTANTE': 'cobró el saldo restante del turno',
        'CONSULTAR': 'consultó', 'EXPORTAR': 'exportó',
    }

    def get_descripcion(self, obj):
        nombre = self.get_usuario_nombre(obj)
        verbo = self.DESCRIPCION_ACCION.get(obj.accion, obj.accion or 'realizó una acción sobre')
        if obj.accion in ('LOGIN', 'LOGOUT', 'LOGIN_GOOGLE') or obj.accion == 'LOGIN_FALLIDO':
            return f"{nombre} {verbo}."
        base = f"{nombre} {verbo} {obj.modelo_afectado or 'el sistema'}"
        if obj.objeto_id:
            base += f" #{obj.objeto_id}"
        if obj.mensaje:
            base += f" — {obj.mensaje}"
        return base + '.'

# ================================
# Recuperar contra desde el login
# ================================
class SolicitarResetPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField()

class ResetPasswordConfirmarSerializer(serializers.Serializer):
    token = serializers.CharField()
    nueva_password = serializers.CharField(min_length=6)
    confirmar_password = serializers.CharField(min_length=6)

    def validate(self, data):
        if data['nueva_password'] != data['confirmar_password']:
            raise serializers.ValidationError("Las contraseñas no coinciden.")
        return data

class LiquidacionSerializer(serializers.ModelSerializer):
    empleado_nombre = serializers.CharField(source='empleado.nombre', read_only=True)
    empleado_apellido = serializers.CharField(source='empleado.apellido', read_only=True)
    fecha_pago = serializers.DateTimeField(format="%Y-%m-%d", read_only=True)

    class Meta:
        model = Liquidacion
        fields = '__all__'

class ImagenBorrableField(serializers.ImageField):
    """
    ImageField que permite ELIMINAR la imagen enviando una cadena vacía
    vía FormData (el frontend hace formData.append('imagen_login', '')).
    Sin esto, DRF falla con 'The submitted data was not a file'.
    """

    def validate_empty_values(self, data):
        # Cadena vacía (multipart) → valor None → borra la imagen
        if data == '':
            return (True, None)
        return super().validate_empty_values(data)


class ConfiguracionSistemaSerializer(serializers.ModelSerializer):
    # ✅ Cambiado a ImageField para que permita RECIBIR y GUARDAR archivos
    logo = serializers.ImageField(required=False, allow_null=True)
    imagen_portada = serializers.ImageField(required=False, allow_null=True)
    # Permite subir/reemplazar y también borrar (cadena vacía → None)
    imagen_login = ImagenBorrableField(required=False, allow_null=True)

    class Meta:
        model = ConfiguracionSistema
        fields = '__all__'

    def validate_montos_rapidos_efectivo(self, value):
        """
        Valida y normaliza los montos rápidos de efectivo del POS.
        Acepta una lista JSON o un string JSON (como llega vía FormData desde el frontend).
        """
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (TypeError, ValueError):
                raise serializers.ValidationError("Formato inválido para los montos rápidos de efectivo.")

        if value is None:
            value = []

        if not isinstance(value, list):
            raise serializers.ValidationError("Los montos rápidos deben ser una lista de montos.")

        montos = []
        for monto in value:
            if isinstance(monto, bool) or not isinstance(monto, (int, float)):
                try:
                    monto = float(monto)
                except (TypeError, ValueError):
                    raise serializers.ValidationError(f"El monto '{monto}' no es un número válido.")
            if monto <= 0:
                raise serializers.ValidationError(f"El monto '{monto}' debe ser positivo.")
            if monto in montos:
                raise serializers.ValidationError(f"El monto '{monto}' está duplicado.")
            # Se guarda como entero si no tiene decimales (ej: 1000 en vez de 1000.0)
            montos.append(int(monto) if float(monto).is_integer() else monto)
        return montos

    def to_representation(self, instance):
        """
        Este método se encarga de que, al ENVIAR datos al frontend,
        la URL del logo/portada sea completa (http://localhost:8000/media/...)
        """
        ret = super().to_representation(instance)
        request = self.context.get('request')
        if instance.logo and request:
            ret['logo'] = request.build_absolute_uri(instance.logo.url)
        if instance.imagen_portada and request:
            ret['imagen_portada'] = request.build_absolute_uri(instance.imagen_portada.url)
        if instance.imagen_login and request:
            ret['imagen_login'] = request.build_absolute_uri(instance.imagen_login.url)
        return ret

#Silla
class SillaSerializer(serializers.ModelSerializer):
    class Meta:
        model = Silla
        fields = '__all__' # Devuelve id, nombre, activa, orden
        extra_kwargs = {
            'nombre': {
                'validators': [] # 🔥 APAGA EL VALIDADOR POR DEFECTO DE DJANGO
            }
        }

    def validate_nombre(self, value):
        """
        Validación que ignora mayúsculas y minúsculas.
        """
        sillas_repetidas = Silla.objects.filter(nombre__iexact=value)
        
        if self.instance:
            sillas_repetidas = sillas_repetidas.exclude(id=self.instance.id)
            
        if sillas_repetidas.exists():
            raise serializers.ValidationError("Ya existe una silla registrada con este nombre.")
            
        return value

class NotaCreditoSerializer(serializers.ModelSerializer):
    usuario_nombre = serializers.CharField(source='usuario.nombre', read_only=True)
    usuario_apellido = serializers.CharField(source='usuario.apellido', read_only=True)
    venta_id = serializers.IntegerField(source='venta.id', read_only=True)
    detalles_venta = serializers.SerializerMethodField()

    class Meta:
        model = NotaCredito
        fields = ['id', 'venta_id', 'usuario_nombre', 'usuario_apellido', 'motivo', 'monto_devuelto', 'fecha', 'detalles_venta']

    def get_detalles_venta(self, obj):
        # Muestra en un texto qué productos se devolvieron
        try:
            detalles = obj.venta.detalles.all()
            return ", ".join([f"{d.producto.nombre if d.producto else 'Turno/Servicio'} x{d.cantidad}" for d in detalles])
        except Exception:
            return "Detalles no disponibles"

# ----------------------------------------------------------------------
# MÓDULO DE CAJA
# ----------------------------------------------------------------------
class CajaSerializer(serializers.ModelSerializer):
    class Meta:
        model = Caja
        fields = '__all__'
        extra_kwargs = {
            'nombre': {
                # 🔥 ESTO APAGA EL VALIDADOR EN INGLÉS DE DJANGO
                'validators': [] 
            }
        }

    def validate_nombre(self, value):
        """
        Al apagar el validador por defecto, esta función ahora ataja TODO:
        nombres exactos, en minúsculas, en mayúsculas... todo.
        """
        # Buscamos si ya existe el nombre (sin importar mayúsculas/minúsculas)
        cajas_repetidas = Caja.objects.filter(nombre__iexact=value)
        
        # Si estamos editando, nos excluimos a nosotros mismos
        if self.instance:
            cajas_repetidas = cajas_repetidas.exclude(id=self.instance.id)
            
        if cajas_repetidas.exists():
            # ÚNICO mensaje de error que va a salir al frontend
            raise serializers.ValidationError("Ya existe una caja registrada con este nombre.")
            
        return value

class MovimientoCajaSerializer(serializers.ModelSerializer):
    # Estos campos "display" agarran el texto legible de los choices del modelo
    tipo_display = serializers.CharField(source='get_tipo_display', read_only=True)
    metodo_pago_display = serializers.CharField(source='get_metodo_pago_display', read_only=True)
    concepto_display = serializers.CharField(source='get_concepto_display', read_only=True)
    
    # Datos extra de trazabilidad para mostrar en la tabla de Vue sin hacer joins extra
    turno_info = serializers.CharField(source='turno_relacionado.__str__', read_only=True)
    venta_info = serializers.CharField(source='venta_relacionada.__str__', read_only=True)

    class Meta:
        model = MovimientoCaja
        fields = '__all__'

class SesionCajaSerializer(serializers.ModelSerializer):
    caja_nombre = serializers.CharField(source='caja.nombre', read_only=True)
    usuario_apertura_nombre = serializers.CharField(source='usuario_apertura.nombre', read_only=True)
    usuario_cierre_nombre = serializers.CharField(source='usuario_cierre.nombre', read_only=True)
    esta_abierta = serializers.ReadOnlyField()
    
    # Campos para auditoría de historial
    diferencia_detalle = serializers.SerializerMethodField()
    total_esperado_cierre = serializers.SerializerMethodField()

    class Meta:
        model = SesionCaja
        fields = [
            'id', 'caja', 'caja_nombre', 'usuario_apertura', 'usuario_apertura_nombre',
            'usuario_cierre', 'usuario_cierre_nombre', 'fecha_apertura', 'fecha_cierre',
            'saldo_inicial_efectivo', 'saldo_inicial_mp', 'saldo_final_efectivo_real', 'saldo_final_mp_real',
            'observaciones', 'esta_abierta',
            'diferencia_detalle', 'total_esperado_cierre'
        ]
        read_only_fields = ['fecha_apertura', 'fecha_cierre', 'usuario_apertura', 'usuario_cierre']

    def get_total_esperado_cierre(self, obj):
        """Calcula el total esperado por método: Efectivo + MP"""
        if obj.esta_abierta: return None
        movs = obj.movimientos.all()
        def sum_m(metodo, tipo):
            return movs.filter(metodo_pago=metodo, tipo=tipo).aggregate(
                t=serializers.models.Sum('monto'))['t'] or Decimal('0')
        esp_ef = obj.saldo_inicial_efectivo + sum_m('EFECTIVO', 'INGRESO') - sum_m('EFECTIVO', 'EGRESO')
        esp_mp = obj.saldo_inicial_mp + sum_m('MERCADO_PAGO', 'INGRESO') - sum_m('MERCADO_PAGO', 'EGRESO')
        return float(esp_ef + esp_mp)

    def get_diferencia_detalle(self, obj):
        """Diferencia = Lo declarado - Lo esperado contablemente"""
        if obj.esta_abierta: return 0
        esperado = Decimal(str(self.get_total_esperado_cierre(obj)))
        real = (obj.saldo_final_efectivo_real or Decimal('0')) + (obj.saldo_final_mp_real or Decimal('0'))
        return float(real - esperado)

# ----------------------------------------------------------------------
# ENVÍOS (Motomandados)
# ----------------------------------------------------------------------
class ConfiguracionLocalSerializer(serializers.ModelSerializer):
    class Meta:
        model = ConfiguracionLocal
        fields = '__all__'

class EnvioSerializer(serializers.ModelSerializer):
    venta_id = serializers.IntegerField(source='venta.id', read_only=True)
    estado_display = serializers.CharField(source='get_estado_display', read_only=True)

    class Meta:
        model = Envio
        fields = [
            'id', 'venta', 'venta_id', 'direccion_entrega',
            'latitud_destino', 'longitud_destino',
            'distancia_km', 'costo_envio', 'estado', 'estado_display',
            'fecha_creacion', 'fecha_actualizacion'
        ]
        read_only_fields = ['distancia_km', 'costo_envio', 'fecha_creacion', 'fecha_actualizacion']

class CrearEnvioSerializer(serializers.ModelSerializer):
    class Meta:
        model = Envio
        fields = ['venta', 'direccion_entrega', 'latitud_destino', 'longitud_destino']

    def validate(self, data):
        from .envio_service import calcular_costo_envio
        costo, distancia, _ = calcular_costo_envio(
            data['latitud_destino'], data['longitud_destino']
        )
        data['distancia_km'] = distancia
        data['costo_envio'] = costo
        return data

class HorarioAtencionSerializer(serializers.ModelSerializer):
    dia_nombre = serializers.CharField(source='get_dia_semana_display', read_only=True)

    class Meta:
        model = HorarioAtencion
        fields = '__all__'

    def validate(self, data):
        def val(field):
            if field in data:
                return data[field]
            if self.instance:
                return getattr(self.instance, field)
            return None

        trabaja = val('trabaja')
        if not trabaja:
            return data

        m_a = val('hora_apertura_manana')
        m_c = val('hora_cierre_manana')
        t_a = val('hora_apertura_tarde')
        t_c = val('hora_cierre_tarde')

        if not (m_a and m_c) and not (t_a and t_c):
            raise serializers.ValidationError(
                'Debe configurar al menos un turno (mañana o tarde/noche) para los días habilitados.'
            )

        if m_a and m_c:
            if m_a >= m_c:
                raise serializers.ValidationError({
                    'hora_cierre_manana': 'La hora de cierre debe ser posterior a la de apertura.'
                })
        if t_a and t_c:
            if t_a >= t_c:
                raise serializers.ValidationError({
                    'hora_cierre_tarde': 'La hora de cierre debe ser posterior a la de apertura.'
                })
        if m_c and t_a and m_c > t_a:
            raise serializers.ValidationError(
                'El turno mañana y el turno tarde/noche no deben superponerse.'
            )

        return data