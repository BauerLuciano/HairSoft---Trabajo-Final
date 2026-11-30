<template>
  <div class="turnos-container">
    <div class="turnos-header">
      <div class="header-content">
        <h1>Mis Turnos</h1>
        <p class="subtitulo">Gestiona y revisa todos tus turnos programados</p>
      </div>
      <button @click="$router.push('/turnos/crear-web')" class="btn-nuevo-turno">
        <CalendarPlus :size="18" />
        Nuevo Turno
      </button>
    </div>

    <div class="tabs-container">
      <div class="tabs-wrapper">
        <button 
          ref="tabProximos"
          :class="['tab', { active: tabActiva === 'proximos' }]" 
          @click="tabActiva = 'proximos'"
        >
          <Clock :size="16" />
          Próximos
          <span v-if="contadorProximos > 0" class="tab-badge">
            {{ contadorProximos }}
          </span>
        </button>
        <button 
          ref="tabHistorial"
          :class="['tab', { active: tabActiva === 'historial' }]" 
          @click="tabActiva = 'historial'"
        >
          <History :size="16" />
          Historial
          <span v-if="contadorHistorial > 0" class="tab-badge">
            {{ contadorHistorial }}
          </span>
        </button>
      </div>
      <div class="tabs-indicator" :style="indicatorStyle"></div>
    </div>

    <div v-if="cargando" class="loading-state">
      <div class="spinner-container">
        <div class="spinner"></div>
        <p>Cargando tus turnos...</p>
      </div>
    </div>

    <div v-else-if="turnosFiltrados.length === 0" class="sin-turnos">
      <div class="sin-turnos-content">
        <CalendarX :size="64" />
        <h3>No tienes turnos {{ tabActiva === 'proximos' ? 'programados' : 'en el historial' }}</h3>
        <p v-if="tabActiva === 'proximos'">
          ¡Programa tu primer turno y disfruta de nuestros servicios!
        </p>
        <p v-else>
          Tu historial de turnos aparecerá aquí una vez que completes tu primer servicio.
        </p>
        <button v-if="tabActiva === 'proximos'" @click="$router.push('/turnos/crear-web')" class="btn-programar">
          <CalendarPlus :size="18" />
          Programar mi primer turno
        </button>
      </div>
    </div>

    <div v-else class="turnos-grid">
      <div v-for="turno in turnosFiltrados" :key="turno.id" class="turno-card">
        <div class="turno-borde" :class="claseEstado(turno.estado)"></div>
        
        <div class="turno-content">
          <div class="turno-header">
            <div class="turno-fecha">
              <span class="fecha-icono"><Calendar :size="15" /></span>
              <span class="fecha-datos">
                <span class="fecha-texto">{{ formatFecha(turno.fecha) }}</span>
                <span class="fecha-hora">{{ turno.hora }}hs</span>
              </span>
            </div>
            <div class="turno-estado">
              <span :class="['estado-badge', claseEstado(turno.estado)]">
                {{ estadoTexto(turno.estado) }}
              </span>
            </div>
          </div>

          <div class="turno-info">
            <h3 class="turno-titulo">{{ turno.servicios }}</h3>
            
            <div class="turno-detalles">
              <div class="detalle-item">
                <span class="detalle-icono"><User :size="14" /></span>
                <span class="detalle-label">Peluquero:</span>
                <span class="detalle-valor">{{ turno.peluquero_nombre || 'No asignado' }}</span>
              </div>
              
              <div class="detalle-item">
                <span class="detalle-icono"><Clock :size="14" /></span>
                <span class="detalle-label">Duración:</span>
                <span class="detalle-valor">{{ turno.duracion || 30 }} minutos</span>
              </div>
            </div>
          </div>

          <div class="turno-footer">
            <div class="turno-pago">
              <div class="pago-principal">
                <div class="precio-total" v-if="esPagoTotal(turno)">
                  <span class="precio-simbolo">$</span>
                  <span class="precio-valor">{{ formatPrecio(turno.monto_total || 0) }}</span>
                </div>
                <div class="precio-total" v-else>
                  <span class="precio-simbolo">$</span>
                  <span class="precio-valor">{{ formatPrecio(turno.monto_seña || 0) }}</span>
                </div>
                <div class="pago-etiquetas">
                  <span class="precio-texto" v-if="esPagoTotal(turno)">Total abonado</span>
                  <span class="precio-texto" v-else>Seña abonada</span>
                  <span v-if="turno.tipo_pago" :class="['pago-badge', esPagoTotal(turno) ? 'pago-total' : 'pago-sena']">
                    {{ esPagoTotal(turno) ? 'Pagado' : 'Seña' }}
                  </span>
                </div>
              </div>

              <span v-if="!esPagoTotal(turno) && turno.tipo_pago === 'SENA_50'" class="saldo-pendiente">
                <span class="saldo-pendiente-label">Saldo:</span>
                <span class="saldo-pendiente-valor">${{ formatPrecio((turno.monto_total || 0) - (turno.monto_seña || 0)) }}</span>
              </span>

              <span v-if="(turno.saldo_a_favor || 0) > 0" class="saldo-favor">
                <span class="saldo-favor-label">Monto a devolver</span>
                <span class="saldo-favor-valor">${{ formatPrecio(turno.saldo_a_favor) }}</span>
              </span>
            </div>
            
            <div v-if="turno.descuento_aplicado && turno.descuento_aplicado > 0" class="descuento-fidelizacion">
              <i class="bi bi-gift me-1"></i>
              <span>Con {{ turno.descuento_aplicado }}% OFF (fidelización)</span>
            </div>
            
            <div class="turno-acciones">
              <button 
                v-if="turno.estado !== 'CANCELADO'"
                @click="descargarComprobantePDF(turno.id, 'turnos')" 
                class="btn-detalles"
                title="Descargar Comprobante PDF"
              >
                <svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="lucide lucide-download"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/></svg>
                PDF
              </button>

              <button 
                v-if="turno.estado === 'RESERVADO'" 
                @click="modificarTurno(turno)" 
                class="btn-modificar"
              >
                <i class="bi bi-pencil-square" style="margin-right: 5px;"></i>
                Modificar
              </button>

              <button 
                v-if="turno.estado === 'RESERVADO'" 
                @click="cancelarTurno(turno)" 
                class="btn-cancelar"
              >
                <XCircle :size="16" />
                Cancelar
              </button>
              
              <button 
                v-if="turno.estado === 'COMPLETADO'" 
                @click="verDetalles(turno)" 
                class="btn-detalles"
              >
                <Eye :size="16" />
                Detalles
              </button>
            </div>
          </div>

          <div v-if="turno.notas" class="turno-notas">
            <MessageSquare :size="14" />
            <span>{{ turno.notas }}</span>
          </div>
        </div>
      </div>
    </div>

    <div v-if="!cargando && tabActiva === 'historial' && totalPaginas > 1" class="paginacion-turnos">
      <div class="paginacion-info">
        <span>Página {{ pagina }} de {{ totalPaginas }}</span>
      </div>
      
      <div class="paginacion-controles">
        <button 
          @click="paginaAnterior" 
          :disabled="pagina === 1" 
          class="btn-pagina prev"
        >
          <ChevronLeft :size="16" />
        </button>
        
        <div class="paginacion-numeros">
          <button
            v-for="num in paginasVisibles"
            :key="num"
            :class="{ active: num === pagina, dots: num === '...' }"
            @click="num !== '...' && cambiarPagina(num)"
            :disabled="num === '...'"
          >
            {{ num }}
          </button>
        </div>
        
        <button 
          @click="paginaSiguiente" 
          :disabled="pagina === totalPaginas" 
          class="btn-pagina next"
        >
          <ChevronRight :size="16" />
        </button>
      </div>
    </div>

    <div v-if="!cargando && turnosFiltrados.length > 0" class="turnos-estadisticas">
      <div class="estadistica-item">
        <Calendar :size="18" />
        <div class="estadistica-info">
          <span class="estadistica-valor">{{ turnosFiltrados.length }}</span>
          <span class="estadistica-label">
            {{ tabActiva === 'proximos' ? 'turnos programados' : 'turnos en historial' }}
          </span>
        </div>
      </div>
      
      <div v-if="tabActiva === 'proximos'" class="estadistica-item">
        <Clock :size="18" />
        <div class="estadistica-info">
          <span class="estadistica-valor">{{ proximoEnDias }} días</span>
          <span class="estadistica-label">para tu próximo turno</span>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import Swal from 'sweetalert2'
import api from '@/services/api'
import {
  Calendar, CalendarPlus, CalendarX, Clock, History,
  ChevronLeft, ChevronRight, User, XCircle,
  Eye, MessageSquare
} from 'lucide-vue-next'

const router = useRouter()
const route = useRoute() 

const turnos = ref([])
const cargando = ref(true)
const tabActiva = ref('proximos')
const pagina = ref(1)
const itemsPorPagina = 6
const tabProximos = ref(null)
const tabHistorial = ref(null)

const cargarMisTurnos = async () => {
  try {
    const response = await api.get('/turnos/mis-turnos/')
    turnos.value = response.data
  } catch (error) {
    console.error('Error cargando turnos:', error)
    Swal.fire({
      icon: 'error',
      title: 'Error',
      text: 'No pudimos cargar tus turnos',
      confirmButtonColor: '#0ea5e9'
    })
  } finally {
    cargando.value = false
  }
}

const formatFecha = (f) => {
  if (!f) return ''
  const [y, m, d] = f.split('-')
  return `${d}/${m}/${y}`
}

const formatPrecio = (p) => parseFloat(p).toLocaleString('es-AR', { minimumFractionDigits: 2 })

// Si lo abonado cubre el total, es pago total aunque el campo tipo_pago haya quedado desactualizado.
const esPagoTotal = (t) => {
  if (t.tipo_pago === 'TOTAL' || !t.tipo_pago) return true
  const total = parseFloat(t.monto_total) || 0
  const abonado = parseFloat(t.monto_seña) || 0
  return total > 0 && abonado >= total
}

const estadoTexto = (estado) => {
  const map = { 'RESERVADO': 'Reservado', 'CANCELADO': 'Cancelado', 'COMPLETADO': 'Completado' }
  return map[estado] || estado
}

const claseEstado = (estado) => {
  const map = { 'RESERVADO': 'reservado', 'CANCELADO': 'cancelado', 'COMPLETADO': 'completado' }
  return map[estado] || 'default'
}

const getMedioPagoTexto = (medio, entidad = null) => {
  const map = { 'MERCADO_PAGO': 'Mercado Pago', 'EFECTIVO': 'Efectivo' }
  return map[medio] || medio
}

const descargarComprobantePDF = async (id, tipo = 'turnos') => {
  try {
    Swal.fire({
      title: 'Generando comprobante...',
      text: 'Por favor espera un momento.',
      allowOutsideClick: false,
      didOpen: () => { Swal.showLoading() }
    });

    const response = await api.get(`/${tipo}/${id}/comprobante-pdf/`, {
      responseType: 'blob' 
    });
    
    const fileURL = window.URL.createObjectURL(new Blob([response.data], { type: 'application/pdf' }));
    const fileLink = document.createElement('a');
    fileLink.href = fileURL;
    fileLink.setAttribute('download', `Comprobante_${tipo}_${id}.pdf`);
    document.body.appendChild(fileLink);
    fileLink.click();
    
    fileLink.remove();
    window.URL.revokeObjectURL(fileURL);
    Swal.close();

  } catch (error) {
    console.error(error);
    Swal.fire('Error', 'No se pudo descargar el PDF.', 'error');
  }
}

const modificarTurno = async (turno) => {
  try {
    let margenConfig = 3;
    try {
      const resConfig = await api.get('/api/configuracion/');
      const raw = resConfig.data && resConfig.data.margen_horas_cancelacion;
      if (typeof raw === 'number') {
        margenConfig = raw;
      }
    } catch (e) { console.error('Error cargando config para modificar', e) }

    const ahora = new Date();
    const fechaTurno = new Date(`${turno.fecha}T${turno.hora}`);
    const horasFaltantes = (fechaTurno - ahora) / (1000 * 60 * 60);

    if (horasFaltantes < margenConfig) {
      const confirmacion = await Swal.fire({
        title: '⚠️ Modificación Tardía',
        html: `
          <div style="text-align: left; font-size: 0.95rem; line-height: 1.5;">
            <p>Según políticas de la empresa, el tiempo límite para modificar es de <strong>${margenConfig} horas</strong> de anticipación.</p>
            <p>Estás intentando modificar tu turno faltando menos tiempo.</p>
            <p style="color: #b91c1c; background: #fef2f2; padding: 10px; border-radius: 8px; border: 1px solid #fecaca;">
              Esto se considera una cancelación tardía. 
              <strong>Se retendrá tu pago/seña actual</strong> y deberás abonar nuevamente el valor del nuevo turno.
            </p>
            <p>¿Estás seguro de que querés continuar y perder tu pago actual?</p>
          </div>
        `,
        icon: 'warning',
        showCancelButton: true,
        confirmButtonColor: '#ef4444',
        cancelButtonColor: '#64748b',
        confirmButtonText: 'Sí, modificar igual',
        cancelButtonText: 'Volver atrás'
      });

      if (confirmacion.isConfirmed) {
        router.push({ 
          path: '/turnos/crear-web', 
          query: { modificar_tarde_id: turno.id } 
        });
      }
    } else {
      const confirmacion = await Swal.fire({
        title: '✏️ Modificar Turno',
        html: `
          <div style="text-align: left; font-size: 0.95rem; line-height: 1.5;">
            <p>Según las políticas de la empresa, tenés un tiempo límite de <strong>${margenConfig} horas</strong> de anticipación para modificar tu turno.</p>
            <p style="color: #15803d; background: #f0fdf4; padding: 10px; border-radius: 8px; border: 1px solid #bbf7d0;">
              Estás dentro del tiempo permitido para reprogramar sin costo adicional. Tu pago o seña será transferido al nuevo horario que elijas.
            </p>
          </div>
        `,
        icon: 'info',
        showCancelButton: true,
        confirmButtonColor: '#0ea5e9',
        cancelButtonColor: '#64748b',
        confirmButtonText: 'Elegir nuevo horario',
        cancelButtonText: 'Cancelar'
      });

      if (confirmacion.isConfirmed) {
        router.push({ 
          path: '/turnos/crear-web', 
          query: { modificar_gratis_id: turno.id } 
        });
      }
    }
  } catch (error) {
    console.error(error);
    Swal.fire('Error', 'No se pudo procesar la solicitud de modificación.', 'error');
  }
}

const cancelarTurno = async (turno) => {
  let margenConfig = 3;
  try {
    const resConfig = await api.get('/api/configuracion/');
    const raw = resConfig.data && resConfig.data.margen_horas_cancelacion;
    if (typeof raw === 'number') {
      margenConfig = raw;
    }
  } catch (error) { console.error(error) }

  const ahora = new Date();
  const fechaTurno = new Date(`${turno.fecha}T${turno.hora}`);
  const horasFaltantes = (fechaTurno - ahora) / (1000 * 60 * 60);
  const hayReembolso = horasFaltantes >= margenConfig;

  const mensajeReembolso = hayReembolso 
    ? (margenConfig === 0
        ? 'Como tu cancelación se realiza antes del inicio del turno, te corresponde la devolución de tu dinero.'
        : `Como estás cancelando con anticipación (más de ${margenConfig}hs), te corresponde la devolución de tu dinero.`)
    : `Estás cancelando con menos de ${margenConfig}hs de anticipación. Según nuestras políticas de cancelación tardía, se pierde el valor de la reserva.`;

  const { value: formValues } = await Swal.fire({
    title: '¿Querés cancelar tu turno?',
    width: '500px',
    html: `
      <div style="text-align: left; font-family: 'Inter', -apple-system, sans-serif;">
        <div style="background: ${hayReembolso ? '#f0fdf4' : '#fef2f2'}; padding: 18px; border-radius: 14px; margin-bottom: 20px; border: 1px solid ${hayReembolso ? '#bbf7d0' : '#fecaca'}; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.05);">
          <div style="display: flex; align-items: center; gap: 10px; margin-bottom: 10px;">
            <span style="font-size: 1.6rem;">${hayReembolso ? '✅' : '⚠️'}</span>
            <span style="font-weight: 800; color: ${hayReembolso ? '#166534' : '#991b1b'}; font-size: 1.1rem;">
              ${hayReembolso ? 'Reembolso garantizado' : 'Sin reembolso'}
            </span>
          </div>
          <p style="color: ${hayReembolso ? '#15803d' : '#991b1b'}; font-size: 0.95rem; margin: 0; line-height: 1.5; font-weight: 500;">
            ${mensajeReembolso}
          </p>
        </div>

        <div style="background: #f8fafc; padding: 18px; border-radius: 14px; border: 1px solid #e2e8f0;">
          ${hayReembolso ? `
          <label style="display:block; margin-bottom:8px; font-weight:700; color: #0f172a; font-size: 0.95rem;">¿Cómo preferís recibir tu dinero?</label>
          <select id="preferencia_reembolso" class="swal2-input" style="width: 100%; margin: 0 0 20px 0; height: 48px; border-radius: 10px; font-size: 0.95rem; font-weight: 600; color: #0f172a; border: 1px solid #0ea5e9; background-color: #f0f9ff;">
            <option value="Mercado Pago"> Devolución a mi cuenta (Mercado Pago)</option>
            <option value="Efectivo"> Paso a buscar el efectivo por el local</option>
          </select>
          <div id="alias_reembolso_wrap" style="display: none; margin-bottom: 20px; background: #f0f9ff; border: 1px solid #bae6fd; border-radius: 10px; padding: 14px;">
            <label style="display:block; margin-bottom:8px; font-weight:700; color: #0f172a; font-size: 0.95rem;">Alias de Mercado Pago para recibir la devolución <span style="color:#dc2626;">*</span></label>
            <input id="alias_reembolso" class="swal2-input" placeholder="ej: mis.pagos.cbu" style="width: 100%; margin: 0; height: 46px; border-radius: 10px; font-size: 0.95rem; padding: 0 12px; border: 1px solid #38bdf8;" />
            <small style="color:#64748b; display:block; margin-top:6px; line-height:1.4;">Escribí el Alias de tu cuenta de Mercado Pago a la que se transferirá la devolución.</small>
          </div>
          ` : ''}

          <label style="display:block; margin-bottom:8px; font-weight:700; color: #334155; font-size: 0.95rem;">¿Por qué necesitás cancelar?</label>
          <select id="motivo" class="swal2-input" style="width: 100%; margin: 0 0 15px 0; height: 48px; border-radius: 10px; font-size: 0.95rem; font-weight: 500; color: #0f172a; border: 1px solid #cbd5e1;">
            <option value="PERSONAL">Motivos personales</option>
            <option value="SALUD">Problema de salud</option>
            <option value="ERROR">Error al reservar</option>
            <option value="HORARIO">Cambio de planes</option>
          </select>
          
          <label style="display:block; margin-bottom:8px; font-weight:700; color: #334155; font-size: 0.95rem;">Comentarios (Opcional):</label>
          <textarea id="obs" class="swal2-textarea" style="width: 100%; margin: 0; height: 80px; border-radius: 10px; font-size: 0.95rem; padding: 12px; border: 1px solid #cbd5e1;" placeholder="Dejanos un mensaje si querés..."></textarea>
        </div>
      </div>
    `,
    icon: 'question',
    showCancelButton: true,
    confirmButtonColor: '#ef4444',
    cancelButtonColor: '#64748b',
    confirmButtonText: 'Sí, cancelar turno',
    cancelButtonText: 'No, mantener turno',
    didOpen: () => {
      const confirmBtn = Swal.getConfirmButton();
      const cancelBtn = Swal.getCancelButton();
      confirmBtn.style.borderRadius = '10px';
      confirmBtn.style.fontWeight = '700';
      cancelBtn.style.borderRadius = '10px';
      cancelBtn.style.fontWeight = '700';
      const selPref = document.getElementById('preferencia_reembolso');
      const aliasWrap = document.getElementById('alias_reembolso_wrap');
      if (selPref && aliasWrap) {
        const toggleAlias = () => {
          aliasWrap.style.display = selPref.value === 'Mercado Pago' ? 'block' : 'none';
        };
        selPref.addEventListener('change', toggleAlias);
        toggleAlias();
      }
    },
    preConfirm: () => {
      const motivo = document.getElementById('motivo').value;
      const obsCliente = document.getElementById('obs').value.trim();
      const preferencia = document.getElementById('preferencia_reembolso') ? document.getElementById('preferencia_reembolso').value : null;
      const aliasInput = document.getElementById('alias_reembolso');
      const alias = aliasInput ? aliasInput.value.trim() : '';

      if (preferencia === 'Mercado Pago' && !alias) {
        Swal.showValidationMessage('Debés ingresar el Alias de tu cuenta de Mercado Pago para recibir la devolución.');
        return false;
      }

      const observacionFinal = preferencia 
        ? `PREFIERE DEVOLUCIÓN EN: ${preferencia}. ${obsCliente}`
        : obsCliente;

      return { 
        motivo: motivo, 
        observaciones: observacionFinal,
        obs_cancelacion: observacionFinal,
        reembolso_alias: preferencia === 'Mercado Pago' ? alias : null
      };
    }
  });

  if (formValues) {
    try {
      Swal.fire({ title: 'Cancelando...', allowOutsideClick: false, didOpen: () => Swal.showLoading() });
      const response = await api.post(`/turnos/cancelar-propio/${turno.id}/`, formValues);
      
      await Swal.fire({ 
        icon: 'success',
        title: 'Turno Cancelado', 
        text: 'Tu turno ha sido cancelado exitosamente.',
        confirmButtonColor: '#0ea5e9'
      });
      cargarMisTurnos();
    } catch (error) {
      const mensaje = error.response?.data?.error || 'No se pudo cancelar el turno.';
      Swal.fire('Error', mensaje, 'error');
    }
  }
}

const verDetalles = async (turno) => {
  try {
    const response = await api.get(`/api/turnos/${turno.id}/`);
    const t = response.data;

    let serviciosHTML = '';
    if (t.servicios && t.servicios.length > 0) {
      serviciosHTML = t.servicios.map(s => `
        <tr style="border-bottom: 1px solid #f1f5f9;">
          <td style="padding: 12px; font-weight: 500; color: #1e293b; font-size: 0.95rem;">${s.nombre}</td>
          <td style="padding: 12px; text-align: right; color: #64748b; font-size: 0.9rem;">${s.duracion}m</td>
          <td style="padding: 12px; text-align: right; font-weight: 700; color: #0f172a;">$${formatPrecio(s.precio)}</td>
        </tr>
      `).join('');
    } else {
      serviciosHTML = `<tr><td colspan="3" style="padding: 15px; text-align: center; color: #94a3b8;">Sin servicios detallados</td></tr>`;
    }

    const pagoTotal = esPagoTotal(t);
    const faltaPagar = pagoTotal ? 0 : (parseFloat(t.monto_total) - parseFloat(t.monto_seña));
    const montoAbonado = pagoTotal ? t.monto_total : t.monto_seña;
    const transactionId1 = t.codigo_transaccion || t.mp_payment_id || 'EFECTIVO';

    const result = await Swal.fire({
      title: `<div style="display: flex; align-items: center; justify-content: center; gap: 10px; color: #0f172a;">
                <span style="font-size: 1.6rem; font-weight: 800; letter-spacing: -0.5px;">Detalle de tu Turno</span>
              </div>`,
      width: '700px',
      background: '#ffffff',
      showConfirmButton: true,
      showCancelButton: true,
      confirmButtonText: '📄 Descargar Comprobante',
      cancelButtonText: 'Cerrar',
      confirmButtonColor: '#3085d6',
      cancelButtonColor: '#64748b',
      html: `
        <div style="font-family: 'Inter', sans-serif; text-align: left;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 25px; padding-bottom: 15px; border-bottom: 2px solid #f1f5f9;">
            <span class="estado-badge ${claseEstado(t.estado)}" style="padding: 8px 16px; border-radius: 30px; font-weight: 700; font-size: 0.9rem;">
              ${estadoTexto(t.estado)}
            </span>
            <div style="font-weight: 600; color: #64748b;">
              📅 ${formatFecha(t.fecha)} - ${t.hora}hs
            </div>
          </div>

          ${t.estado === 'CANCELADO' ? `
            <div style="background: #fef2f2; border: 1px solid #fecaca; border-radius: 12px; padding: 15px; margin-bottom: 20px;">
              <div style="color: #991b1b; font-weight: 700; font-size: 0.85rem; text-transform: uppercase;">Motivo de Cancelación</div>
              <div style="color: #7f1d1d; font-size: 1.1rem; font-weight: 600;">${t.motivo_cancelacion || 'No especificado'}</div>
              ${t.obs_cancelacion ? `<div style="color: #b91c1c; font-size: 0.9rem; margin-top: 5px; font-style: italic;">"${t.obs_cancelacion}"</div>` : ''}
            </div>
          ` : ''}

          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 15px; margin-bottom: 25px;">
            <div style="background: #f8fafc; padding: 15px; border-radius: 12px; border: 1px solid #e2e8f0;">
              <div style="font-weight: 700; color: #475569; font-size: 0.8rem; text-transform: uppercase; margin-bottom: 5px;">Profesional</div>
              <div style="font-size: 1.1rem; font-weight: 700; color: #0f172a;">${t.peluquero_nombre}</div>
            </div>
            <div style="background: #f8fafc; padding: 15px; border-radius: 12px; border: 1px solid #e2e8f0;">
              <div style="font-weight: 700; color: #475569; font-size: 0.8rem; text-transform: uppercase; margin-bottom: 5px;">Duración Total</div>
              <div style="font-size: 1.1rem; font-weight: 700; color: #0f172a;">${t.duracion_total || t.duracion || 30} min</div>
            </div>
          </div>

          <div style="margin-bottom: 25px;">
            <h4 style="font-size: 0.85rem; font-weight: 700; color: #64748b; text-transform: uppercase; margin-bottom: 10px;">Servicios Contratados</h4>
            <div style="border: 1px solid #e2e8f0; border-radius: 12px; overflow: hidden;">
              <table style="width: 100%; border-collapse: collapse;">
                <thead style="background: #f1f5f9;">
                  <tr>
                    <th style="padding: 10px; text-align: left; font-size: 0.8rem;">Servicio</th>
                    <th style="padding: 10px; text-align: right; font-size: 0.8rem;">Tiempo</th>
                    <th style="padding: 10px; text-align: right; font-size: 0.8rem;">Precio</th>
                  </tr>
                </thead>
                <tbody>
                  ${serviciosHTML}
                </tbody>
              </table>
            </div>
          </div>

          <div style="background: linear-gradient(145deg, #1e293b, #0f172a); padding: 20px; border-radius: 16px; color: white;">
            <div style="display: flex; justify-content: space-between; margin-bottom: 15px;">
              <h4 style="margin:0; font-size: 0.9rem; font-weight: 600; color: #94a3b8;">Resumen Económico</h4>
              <span style="color: #4ade80; font-weight: 800; font-size: 1.2rem;">Total: $${formatPrecio(t.monto_total)}</span>
            </div>
            <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 20px; margin-bottom: 15px; border-bottom: 1px solid #334155; padding-bottom: 15px;">
              <div>
                <span style="font-size: 0.75rem; color: #94a3b8; text-transform: uppercase;">Has Abonado</span>
                <div style="font-size: 1.4rem; font-weight: 700; color: #4ade80;">$${formatPrecio(montoAbonado)}</div>
              </div>
              <div>
                <span style="font-size: 0.75rem; color: #94a3b8; text-transform: uppercase;">Saldo Pendiente</span>
                <div style="font-size: 1.4rem; font-weight: 700; color: ${faltaPagar > 0 ? '#fbbf24' : '#ffffff'};">$${formatPrecio(faltaPagar)}</div>
              </div>
            </div>
            <div style="display: flex; flex-direction: column; gap: 10px;">
              <div>
                <span style="font-size: 0.65rem; color: #94a3b8; text-transform: uppercase; font-weight: 700;">${t.medio_pago_restante ? 'Primer Pago (Seña)' : 'Detalle de Pago'}</span>
                <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 4px;">
                  <span style="font-size: 0.85rem;">💳 ${getMedioPagoTexto(t.medio_pago, t.entidad_pago)}</span>
                  <span style="font-family: monospace; font-size: 0.85rem; color: #a5f3fc;">Ref: ${transactionId1}</span>
                </div>
              </div>
              ${t.medio_pago_restante ? `
                <div style="border-top: 1px dashed #334155; pt: 8px; margin-top: 5px;">
                  <span style="font-size: 0.65rem; color: #94a3b8; text-transform: uppercase; font-weight: 700;">Segundo Pago (Saldo en Local)</span>
                  <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 4px;">
                    <span style="font-size: 0.85rem;">💵 ${getMedioPagoTexto(t.medio_pago_restante, t.entidad_pago_restante)}</span>
                    <span style="font-family: monospace; font-size: 0.85rem; color: #a5f3fc;">Ref: ${t.codigo_transaccion_restante || 'PRESENCIAL'}</span>
                  </div>
                </div>
              ` : ''}
            </div>
          </div>

          ${t.notas ? `
            <div style="margin-top: 20px; padding: 12px; background: #fffbeb; border-radius: 10px; border-left: 4px solid #f59e0b; color: #92400e; font-size: 0.9rem;">
              <strong>Nota del Peluquero:</strong> ${t.notas}
            </div>
          ` : ''}
        </div>
      `
    });

    if (result.isConfirmed) {
      await descargarComprobantePDF(t.id, 'turnos');
    }

  } catch (error) {
    console.error(error);
    Swal.fire({ icon: 'error', title: 'Error', text: 'No se pudo cargar el detalle del turno.', confirmButtonColor: '#0ea5e9' });
  }
};

const mostrarAlertaFelicidades = async (turnoId) => {
  try {
    const res = await api.get(`/api/turnos/${turnoId}/`);
    const t = res.data;
    
    // Lógica para diferenciar qué texto mostrar según si pagó total o seña
    const esSena = !esPagoTotal(t);
    const textoPago = esSena ? 'Seña abonada (50%)' : 'Total abonado';
    const montoPagado = esSena ? (t.monto_seña || 0) : (t.monto_total || 0);
    const montoPendiente = esSena ? ((t.monto_total || 0) - (t.monto_seña || 0)) : 0;
    const total = t.monto_total || 0;
    const serviciosList = t.servicios || [];

    const result = await Swal.fire({
      title: '<span style="color: #047857; font-weight: 800; font-size: 1.5rem;">¡Reserva Confirmada! 🎉</span>',
      html: `
        <div style="text-align: left; font-family: system-ui, -apple-system, sans-serif;">
          
          <div style="background: #f0fdf4; padding: 1rem; border-radius: 12px; margin-bottom: 1.2rem; text-align: center;">
            <p style="margin:0; font-size: 0.95rem; color: #166534;">
              Tu turno ha sido agendado exitosamente.
            </p>
          </div>

          <div style="background: white; border-radius: 12px; border: 1px solid #e2e8f0; overflow: hidden; margin-bottom: 1rem;">
            <div style="padding: 1rem 1.2rem; border-bottom: 1px solid #f1f5f9;">
              <div style="display: flex; align-items: center; gap: 10px;">
                <span style="background: #eff6ff; color: #3b82f6; width: 32px; height: 32px; display: flex; align-items: center; justify-content: center; border-radius: 8px; font-size: 1rem;">📅</span>
                <div>
                  <div style="font-size: 0.75rem; color: #64748b; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px;">Fecha y Hora</div>
                  <div style="color: #0f172a; font-weight: 700; font-size: 1rem;">${formatFecha(t.fecha)} - ${t.hora} hs</div>
                </div>
              </div>
            </div>
            <div style="padding: 1rem 1.2rem; border-bottom: 1px solid #f1f5f9;">
              <div style="display: flex; align-items: center; gap: 10px;">
                <span style="background: #fdf4ff; color: #d946ef; width: 32px; height: 32px; display: flex; align-items: center; justify-content: center; border-radius: 8px; font-size: 1rem;">💇‍♂️</span>
                <div>
                  <div style="font-size: 0.75rem; color: #64748b; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px;">Profesional</div>
                  <div style="color: #0f172a; font-weight: 700; font-size: 1rem;">${t.peluquero_nombre}</div>
                </div>
              </div>
            </div>
            ${serviciosList.length > 0 ? `
            <div style="padding: 1rem 1.2rem;">
              <div style="font-size: 0.75rem; color: #64748b; font-weight: 600; text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 8px;">Servicios</div>
              ${serviciosList.map(s => `
                <div style="display: flex; justify-content: space-between; padding: 4px 0; font-size: 0.9rem;">
                  <span style="color: #334155;">${s.nombre}</span>
                  <span style="color: #0f172a; font-weight: 600;">$${formatPrecio(s.precio)}</span>
                </div>
              `).join('')}
              <div style="border-top: 1px solid #e2e8f0; margin-top: 6px; padding-top: 8px; display: flex; justify-content: space-between;">
                <span style="font-weight: 700; color: #0f172a;">Total del turno</span>
                <span style="font-weight: 800; color: #047857; font-size: 1.05rem;">$${formatPrecio(total)}</span>
              </div>
            </div>
            ` : ''}
          </div>

          <div style="background: linear-gradient(135deg, #059669, #047857); border-radius: 12px; padding: 1.2rem; color: white;">
            <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: ${esSena ? '10px' : '0'};">
              <div style="display: flex; align-items: center; gap: 8px;">
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"></path><polyline points="22 4 12 14.01 9 11.01"></polyline></svg>
                <span style="font-weight: 600; font-size: 0.9rem;">${textoPago}</span>
              </div>
              <span style="font-weight: 800; font-size: 1.2rem;">$${formatPrecio(montoPagado)}</span>
            </div>
            
            ${esSena ? `
            <div style="border-top: 1px dashed rgba(255,255,255,0.35); padding-top: 10px; display: flex; justify-content: space-between; align-items: center;">
              <span style="font-weight: 500; font-size: 0.85rem; opacity: 0.9;">Saldo a pagar en el local</span>
              <span style="font-weight: 700; font-size: 1rem;">$${formatPrecio(montoPendiente)}</span>
            </div>
            ` : ''}
          </div>

        </div>
      `,
      icon: 'none',
      showCancelButton: true,
      confirmButtonColor: '#10b981',
      cancelButtonColor: '#64748b',
      confirmButtonText: '<i class="bi bi-file-earmark-pdf me-2"></i>Descargar Comprobante',
      cancelButtonText: 'Entendido',
      width: '480px',
      padding: '1.5em',
      customClass: {
        popup: 'swal-custom-radius',
        confirmButton: 'swal-btn-shadow'
      }
    });

    if (result.isConfirmed) {
      await descargarComprobantePDF(turnoId, 'turnos');
    }

    router.replace({ query: {} });
  } catch (e) { console.error(e) }
}

onMounted(async () => {
  const token = localStorage.getItem('token'); 
  if (token) {
    await cargarMisTurnos();
  }
  
  const query = route.query;
  
  // 🔥 FIX DE LA LÓGICA DE MERCADO PAGO 🔥
  if (query.status === 'approved' && query.external_reference) {
    const turnoId = query.external_reference.replace('TURNO_', '');
    mostrarAlertaFelicidades(turnoId);
  } 
  else if (query.pago_exitoso === 'true' && query.turno_id) {
    if (query.tipo !== 'pedido') mostrarAlertaFelicidades(query.turno_id); 
    router.replace({ query: {} }); 
  }
})

const turnosFiltrados = computed(() => {
  const hoy = new Date().toISOString().split('T')[0]
  let filtrados = tabActiva.value === 'proximos' 
    ? turnos.value.filter(t => t.fecha >= hoy && t.estado === 'RESERVADO').sort((a, b) => new Date(b.fecha + 'T' + b.hora) - new Date(a.fecha + 'T' + a.hora))
    : turnos.value.filter(t => t.fecha < hoy || ['CANCELADO', 'COMPLETADO'].includes(t.estado)).sort((a, b) => new Date(b.fecha + 'T' + b.hora) - new Date(a.fecha + 'T' + a.hora))
  
  if (tabActiva.value === 'historial') {
    const inicio = (pagina.value - 1) * itemsPorPagina
    return filtrados.slice(inicio, inicio + itemsPorPagina)
  }
  return filtrados
})

const contadorProximos = computed(() => turnos.value.filter(t => t.fecha >= new Date().toISOString().split('T')[0] && t.estado === 'RESERVADO').length)
const contadorHistorial = computed(() => turnos.value.filter(t => t.fecha < new Date().toISOString().split('T')[0] || ['CANCELADO', 'COMPLETADO'].includes(t.estado)).length)
const proximoEnDias = computed(() => {
  const proximos = turnos.value.filter(t => t.fecha >= new Date().toISOString().split('T')[0] && t.estado === 'RESERVADO')
  if (proximos.length === 0) return 0
  return Math.max(0, Math.ceil((new Date(proximos[0].fecha) - new Date()) / (1000 * 60 * 60 * 24)))
})

const totalPaginas = computed(() => tabActiva.value !== 'historial' ? 1 : Math.max(1, Math.ceil(turnos.value.filter(t => t.fecha < new Date().toISOString().split('T')[0] || ['CANCELADO', 'COMPLETADO'].includes(t.estado)).length / itemsPorPagina)))
const paginasVisibles = computed(() => {
  const total = totalPaginas.value, current = pagina.value, pages = []
  if (total <= 5) for (let i = 1; i <= total; i++) pages.push(i)
  else if (current <= 3) { for (let i = 1; i <= 4; i++) pages.push(i); pages.push('...', total) }
  else if (current >= total - 2) { pages.push(1, '...'); for (let i = total - 3; i <= total; i++) pages.push(i) }
  else { pages.push(1, '...', current - 1, current, current + 1, '...', total) }
  return pages
})

const indicatorStyle = computed(() => ({ transform: `translateX(${tabActiva.value === 'proximos' ? '0' : '100'}%)`, width: '50%' }))
const paginaAnterior = () => { if (pagina.value > 1) pagina.value-- }
const paginaSiguiente = () => { if (pagina.value < totalPaginas.value) pagina.value++ }
const cambiarPagina = (num) => { if (num !== '...') pagina.value = num }
watch(tabActiva, () => { pagina.value = 1 })
</script>

<style scoped>
/* ========================================
   📅 MIS TURNOS - DISEÑO ESPECTACULAR
   ======================================== */

.turnos-container {
  padding: 30px;
  max-width: 1200px;
  margin: 0 auto;
}

/* HEADER */
.turnos-header {
  background: var(--bg-secondary);
  border-radius: 20px;
  padding: 40px;
  margin-bottom: 30px;
  border: 1px solid var(--border-color);
  position: relative;
  overflow: hidden;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 20px;
}

.turnos-header::before {
  content: '';
  position: absolute;
  top: 0; left: 0; right: 0;
  height: 4px;
  background: linear-gradient(90deg, #0ea5e9, #0284c7, #0369a1, #0284c7, #0ea5e9);
}

.header-content {
  flex: 1;
  min-width: 300px;
}

.header-content h1 {
  margin: 0;
  font-size: 2.8rem;
  background: linear-gradient(135deg, var(--text-primary), #0ea5e9);
  -webkit-background-clip: text;
  -webkit-text-fill-color: transparent;
  font-weight: 900;
  letter-spacing: 1px;
  margin-bottom: 10px;
}

.subtitulo {
  color: var(--text-secondary);
  font-size: 1.1rem;
  max-width: 600px;
  line-height: 1.5;
}

.btn-nuevo-turno {
  background: linear-gradient(135deg, #0ea5e9, #0284c7);
  color: white;
  border: none;
  padding: 14px 28px;
  border-radius: 12px;
  font-weight: 800;
  cursor: pointer;
  transition: all 0.3s ease;
  text-transform: uppercase;
  letter-spacing: 1px;
  font-size: 0.95rem;
  box-shadow: 0 6px 20px rgba(14, 165, 233, 0.35);
  position: relative;
  overflow: hidden;
  display: flex;
  align-items: center;
  gap: 10px;
  white-space: nowrap;
}

.btn-nuevo-turno::before {
  content: '';
  position: absolute;
  top: 0;
  left: -100%;
  width: 100%;
  height: 100%;
  background: linear-gradient(90deg, transparent, rgba(255, 255, 255, 0.3), transparent);
  transition: left 0.5s;
}

.btn-nuevo-turno:hover::before {
  left: 100%;
}

.btn-nuevo-turno:hover {
  transform: translateY(-3px);
  box-shadow: 0 10px 30px rgba(14, 165, 233, 0.5);
  background: linear-gradient(135deg, #0284c7, #0369a1);
}

/* TABS MEJORADAS - ARREGLADO */
.tabs-container {
  background: rgb(27, 48, 101);
  border-radius: 16px;
  padding: 10px;
  margin-bottom: 30px;
  border: 1px solid var(--border-color);
  position: relative;
  overflow: hidden;
}

.tabs-wrapper {
  display: flex;
  position: relative;
  z-index: 1;
}

.tab {
  flex: 1;
  background: none;
  border: none;
  padding: 16px 24px;
  color: var(--text-secondary);
  font-size: 1rem;
  font-weight: 700;
  cursor: pointer;
  transition: all 0.3s ease;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  position: relative;
  border-radius: 12px;
  z-index: 2;
}

.tab:hover:not(.active) {
  background: rgba(255, 255, 255, 0.05);
}

.tab.active {
  color: white;
}

.tabs-indicator {
  position: absolute;
  top: 10px;
  left: 10px;
  width: calc(50% - 10px);
  height: calc(100% - 20px);
  border-radius: 12px;
  transition: transform 0.3s cubic-bezier(0.4, 0, 0.2, 1);
  box-shadow: 0 4px 12px rgba(255, 255, 255, 0.3);
  z-index: 1;
}

.tab-badge {
  background: rgba(255, 255, 255, 0.2);
  color: white;
  padding: 2px 8px;
  border-radius: 20px;
  font-size: 0.75rem;
  font-weight: 800;
  min-width: 20px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.tab.active .tab-badge {
  background: rgba(255, 255, 255, 0.3);
}

/* LOADING STATE */
.loading-state {
  display: flex;
  justify-content: center;
  align-items: center;
  min-height: 300px;
  background: var(--bg-secondary);
  border-radius: 20px;
  border: 1px solid var(--border-color);
}

.spinner-container {
  text-align: center;
  color: var(--text-secondary);
}

.spinner {
  border: 3px solid rgba(255, 255, 255, 0.1);
  border-radius: 50%;
  border-top: 3px solid #0ea5e9;
  width: 40px;
  height: 40px;
  animation: spin 1s linear infinite;
  margin: 0 auto 20px;
}

@keyframes spin {
  0% { transform: rotate(0deg); }
  100% { transform: rotate(360deg); }
}

/* SIN TURNOS */
.sin-turnos {
  text-align: center;
  padding: 80px 20px;
  background: var(--bg-secondary);
  border-radius: 20px;
  border: 1px solid var(--border-color);
  margin: 40px 0;
}

.sin-turnos svg {
  color: var(--text-tertiary);
  margin-bottom: 25px;
  opacity: 0.5;
}

.sin-turnos h3 {
  color: var(--text-primary);
  margin-bottom: 12px;
  font-size: 1.8rem;
  font-weight: 800;
}

.sin-turnos p {
  color: var(--text-secondary);
  margin-bottom: 30px;
  max-width: 500px;
  margin-left: auto;
  margin-right: auto;
  font-size: 1.1rem;
  line-height: 1.5;
}

.btn-programar {
  background: var(--bg-primary);
  color: var(--text-primary);
  border: 2px solid var(--border-color);
  padding: 14px 28px;
  border-radius: 12px;
  font-weight: 700;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 10px;
  transition: all 0.3s ease;
  font-size: 1rem;
}

.btn-programar:hover {
  background: var(--hover-bg);
  transform: translateY(-2px);
  border-color: #0ea5e9;
  color: #0ea5e9;
}

/* GRID DE TURNOS */
.turnos-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(350px, 1fr));
  gap: 25px;
  margin-bottom: 40px;
}

.turno-card {
  background: var(--bg-secondary);
  border-radius: 16px;
  overflow: hidden;
  border: 1px solid var(--border-color);
  transition: all 0.3s ease;
  position: relative;
  display: flex;
  box-shadow: 0 2px 8px rgba(0,0,0,0.04);
}

.turno-card:hover {
  transform: translateY(-4px);
  box-shadow: 0 12px 28px rgba(0, 0, 0, 0.1);
  border-color: #0ea5e9;
}

/* BORDE DE ESTADO */
.turno-borde {
  width: 6px;
  min-height: 100%;
}

.turno-borde.reservado {
  background: linear-gradient(to bottom, #f59e0b, #fbbf24);
}

.turno-borde.confirmado {
  background: linear-gradient(to bottom, #10b981, #34d399);
}

.turno-borde.cancelado {
  background: linear-gradient(to bottom, #ef4444, #f87171);
}

.turno-borde.completado {
  background: linear-gradient(to bottom, #0ea5e9, #60a5fa);
}

/* CONTENIDO DEL TURNO */
.turno-content {
  padding: 20px 24px;
  flex: 1;
}

/* HEADER DEL TURNO */
.turno-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 18px;
  padding-bottom: 16px;
  border-bottom: 1px solid var(--border-color);
}

.turno-fecha {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.fecha-icono {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  border-radius: 12px;
  background: rgba(14, 165, 233, 0.1);
  border: 1px solid rgba(14, 165, 233, 0.22);
  color: #0ea5e9;
  flex-shrink: 0;
}

.fecha-datos {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.fecha-texto {
  font-size: 1.05rem;
  font-weight: 800;
  color: var(--text-primary);
  line-height: 1.15;
}

.fecha-hora {
  background: var(--bg-primary);
  color: var(--text-secondary);
  padding: 3px 10px;
  border-radius: 20px;
  font-size: 0.78rem;
  font-weight: 700;
  border: 1px solid var(--border-color);
  width: fit-content;
}

.turno-estado {
  flex-shrink: 0;
  margin-left: auto;
}

.estado-badge {
  padding: 6px 14px;
  border-radius: 20px;
  font-size: 0.75rem;
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.estado-badge.reservado {
  background: rgba(245, 158, 11, 0.1);
  color: #f59e0b;
  border: 1px solid rgba(245, 158, 11, 0.3);
}

.estado-badge.confirmado {
  background: rgba(16, 185, 129, 0.1);
  color: #10b981;
  border: 1px solid rgba(16, 185, 129, 0.3);
}

.estado-badge.cancelado {
  background: rgba(239, 68, 68, 0.1);
  color: #ef4444;
  border: 1px solid rgba(239, 68, 68, 0.3);
  text-decoration: line-through;
}

.estado-badge.completado {
  background: rgba(14, 165, 233, 0.1);
  color: #0ea5e9;
  border: 1px solid rgba(14, 165, 233, 0.3);
}

/* INFO DEL TURNO */
.turno-info {
  margin-bottom: 18px;
}

.turno-titulo {
  margin: 0 0 14px 0;
  font-size: 1.22rem;
  color: var(--text-primary);
  font-weight: 800;
  line-height: 1.35;
}

.turno-detalles {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.detalle-item {
  display: flex;
  align-items: center;
  gap: 9px;
  color: var(--text-secondary);
  font-size: 0.93rem;
}

.detalle-icono {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: var(--bg-primary);
  border: 1px solid var(--border-color);
  color: var(--text-tertiary);
  flex-shrink: 0;
}

.detalle-icono svg {
  display: block;
}

.detalle-label {
  font-weight: 600;
  min-width: 80px;
}

.detalle-valor {
  color: var(--text-primary);
  font-weight: 600;
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}

/* FOOTER DEL TURNO */
.turno-footer {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-top: 16px;
  border-top: 1px solid var(--border-color);
}

.turno-pago {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 13px 16px;
  background: var(--bg-primary);
  border: 1px solid var(--border-color);
  border-radius: 14px;
}

.pago-principal {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}

.precio-total {
  display: flex;
  align-items: baseline;
  gap: 2px;
}

.precio-simbolo {
  font-size: 1.05rem;
  font-weight: 800;
  color: var(--text-primary);
}

.precio-valor {
  font-size: 1.55rem;
  font-weight: 900;
  color: var(--text-primary);
  line-height: 1;
}

.pago-etiquetas {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 5px;
}

.precio-texto {
  color: var(--text-tertiary);
  font-size: 0.82rem;
  font-weight: 600;
  white-space: nowrap;
}

.pago-badge {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 6px;
  font-size: 0.7rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}
.pago-badge.pago-total {
  background: rgba(16, 185, 129, 0.12);
  color: #059669;
  border: 1px solid rgba(16, 185, 129, 0.25);
}
.pago-badge.pago-sena {
  background: rgba(245, 158, 11, 0.12);
  color: #d97706;
  border: 1px solid rgba(245, 158, 11, 0.25);
}

.saldo-pendiente {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 6px 12px;
  border-radius: 10px;
  background: rgba(245, 158, 11, 0.12);
  border: 1px solid rgba(245, 158, 11, 0.25);
}

.saldo-pendiente-label {
  font-size: 0.72rem;
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.4px;
  color: #b45309;
}

.saldo-pendiente-valor {
  font-size: 0.95rem;
  font-weight: 800;
  color: #d97706;
}

.saldo-favor {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 6px 12px;
  border-radius: 10px;
  background: rgba(16, 185, 129, 0.12);
  border: 1px solid rgba(16, 185, 129, 0.3);
}

.saldo-favor-label {
  font-size: 0.72rem;
  font-weight: 800;
  text-transform: uppercase;
  letter-spacing: 0.4px;
  color: #047857;
}

.saldo-favor-valor {
  font-size: 0.95rem;
  font-weight: 800;
  color: #059669;
}

.turno-acciones {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-self: flex-end;
}

/* 🔥 ESTILOS PARA EL NUEVO BOTÓN MODIFICAR */
.btn-modificar {
  background: rgba(245, 158, 11, 0.1);
  color: #f59e0b;
  border: 1px solid rgba(245, 158, 11, 0.3);
  padding: 8px 16px;
  border-radius: 10px;
  font-weight: 700;
  font-size: 0.85rem;
  cursor: pointer;
  display: flex;
  align-items: center;
  transition: all 0.3s ease;
  white-space: nowrap;
}

.btn-modificar:hover {
  background: rgba(245, 158, 11, 0.2);
  transform: translateY(-2px);
  box-shadow: 0 4px 12px rgba(245, 158, 11, 0.2);
}

.btn-cancelar {
  background: rgba(239, 68, 68, 0.1);
  color: #ef4444;
  border: 1px solid rgba(239, 68, 68, 0.3);
  padding: 8px 16px;
  border-radius: 10px;
  font-weight: 700;
  font-size: 0.85rem;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 6px;
  transition: all 0.3s ease;
  white-space: nowrap;
}

.btn-cancelar:hover {
  background: rgba(239, 68, 68, 0.2);
  transform: translateY(-2px);
  box-shadow: 0 4px 12px rgba(239, 68, 68, 0.2);
}

.no-cancelable {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--text-tertiary);
  font-size: 0.8rem;
  font-style: italic;
}

.no-cancelable svg {
  color: #f59e0b;
}

.btn-detalles {
  background: rgba(14, 165, 233, 0.1);
  color: #0ea5e9;
  border: 1px solid rgba(14, 165, 233, 0.3);
  padding: 8px 16px;
  border-radius: 10px;
  font-weight: 700;
  font-size: 0.85rem;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 6px;
  transition: all 0.3s ease;
  white-space: nowrap;
}

.btn-detalles:hover {
  background: rgba(14, 165, 233, 0.2);
  transform: translateY(-2px);
  box-shadow: 0 4px 12px rgba(14, 165, 233, 0.2);
}

/* NOTAS DEL TURNO */
.turno-notas {
  margin-top: 15px;
  padding: 12px;
  background: rgba(14, 165, 233, 0.05);
  border-radius: 10px;
  border: 1px solid rgba(14, 165, 233, 0.1);
  display: flex;
  align-items: flex-start;
  gap: 10px;
  color: var(--text-secondary);
  font-size: 0.9rem;
}

.turno-notas svg {
  color: #0ea5e9;
  flex-shrink: 0;
  margin-top: 2px;
}

/* PAGINACIÓN */
.paginacion-turnos {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 25px;
  background: var(--bg-secondary);
  border-radius: 16px;
  border: 1px solid var(--border-color);
  margin: 40px 0;
  flex-wrap: wrap;
  gap: 20px;
}

.descuento-fidelizacion {
  background: linear-gradient(135deg, #f59e0b, #d97706);
  color: white;
  padding: 6px 12px;
  border-radius: 20px;
  font-size: 0.8rem;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  margin: 0;
  font-weight: 600;
}

.paginacion-info {
  color: var(--text-secondary);
  font-weight: 600;
  font-size: 0.95rem;
}

.paginacion-controles {
  display: flex;
  align-items: center;
  gap: 10px;
}

.btn-pagina {
  background: var(--bg-primary);
  color: var(--text-primary);
  border: 2px solid var(--border-color);
  width: 46px;
  height: 46px;
  border-radius: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: all 0.3s ease;
}

.btn-pagina:hover:not(:disabled) {
  background: var(--hover-bg);
  border-color: #0ea5e9;
  color: #0ea5e9;
  transform: translateY(-2px);
}

.btn-pagina:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.paginacion-numeros {
  display: flex;
  gap: 6px;
}

.paginacion-numeros button {
  min-width: 46px;
  height: 46px;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 12px;
  font-weight: 700;
  cursor: pointer;
  background: var(--bg-primary);
  color: var(--text-secondary);
  border: 2px solid var(--border-color);
  transition: all 0.3s ease;
  font-size: 0.95rem;
}

.paginacion-numeros button:hover:not(:disabled) {
  background: var(--hover-bg);
  color: var(--text-primary);
}

.paginacion-numeros button.active {
  background: #0ea5e9;
  color: white;
  border-color: #0ea5e9;
}

.paginacion-numeros button.dots {
  background: none;
  border: none;
  cursor: default;
  color: var(--text-tertiary);
  min-width: 30px;
}

.paginacion-numeros button.dots:hover {
  background: none;
}

/* ESTADÍSTICAS */
.turnos-estadisticas {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 20px;
  margin-top: 30px;
}

.estadistica-item {
  background: var(--bg-secondary);
  border-radius: 16px;
  padding: 20px;
  border: 1px solid var(--border-color);
  display: flex;
  align-items: center;
  gap: 15px;
}

.estadistica-item svg {
  color: #0ea5e9;
  background: rgba(14, 165, 233, 0.1);
  padding: 12px;
  border-radius: 12px;
}

.estadistica-info {
  display: flex;
  flex-direction: column;
}

.estadistica-valor {
  font-size: 1.8rem;
  font-weight: 900;
  color: var(--text-primary);
  line-height: 1;
  margin-bottom: 4px;
}

.estadistica-label {
  color: var(--text-secondary);
  font-size: 0.9rem;
  font-weight: 500;
}

/* RESPONSIVE */
@media (max-width: 1024px) {
  .turnos-grid {
    grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
  }
}

@media (max-width: 768px) {
  .turnos-container {
    padding: 20px 15px;
  }
  
  .turnos-header {
    padding: 30px 25px;
    flex-direction: column;
    text-align: center;
    gap: 25px;
  }
  
  .header-content {
    min-width: auto;
  }
  
  .header-content h1 {
    font-size: 2.2rem;
  }
  
  .turnos-grid {
    grid-template-columns: 1fr;
  }
  
  .turno-footer {
    flex-direction: column;
    align-items: stretch;
    gap: 14px;
  }
  
  .turno-acciones {
    justify-content: stretch;
    flex-direction: column;
    align-self: stretch;
  }
  
  .turno-acciones .btn-detalles,
  .turno-acciones .btn-modificar,
  .turno-acciones .btn-cancelar {
    width: 100%;
    justify-content: center;
  }
  
  .paginacion-turnos {
    flex-direction: column;
    text-align: center;
    gap: 25px;
  }
  
  .paginacion-info {
    text-align: center;
    width: 100%;
  }
}

@media (max-width: 480px) {
  .header-content h1 {
    font-size: 1.8rem;
  }
  
  .subtitulo {
    font-size: 1rem;
  }
  
  .btn-nuevo-turno {
    width: 100%;
    justify-content: center;
  }
  
  .tab {
    padding: 14px 16px;
    font-size: 0.9rem;
  }
  
  .detalle-item {
    flex-wrap: wrap;
  }
  
  .detalle-label {
    min-width: 70px;
  }
  
  .precio-valor {
    font-size: 1.5rem;
  }
  
  .turno-pago {
    flex-direction: column;
    align-items: stretch;
  }
  
  .pago-principal {
    flex-wrap: wrap;
  }
  
  .turnos-estadisticas {
    grid-template-columns: 1fr;
  }
}
</style>