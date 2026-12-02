export interface Closer {
  id: string;
  nome: string;
  numero_whatsapp: string;
  arquivado_em: string | null;
  created_at: string;
  updated_at: string;
}

export interface CloserPayload {
  nome: string;
  numero_whatsapp: string;
}
