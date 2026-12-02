import type { Funil } from "@/types/macro";

export interface FunilConfig {
  funil: Funil;
  nome: string;
  mensagem_convite_template: string | null;
  configurado: boolean;
  created_at: string;
  updated_at: string;
}

export interface FunilNovoPayload {
  nome: string;
  mensagem_convite_template: string | null;
}

export interface FunilConfigPayload {
  mensagem_convite_template: string | null;
}

export const PLACEHOLDERS_CONVITE = [
  "{nome}",
  "{nome_completo}",
  "{data_call}",
  "{hora_call}",
  "{link_convite}",
  "{funil}",
  "{contexto}",
] as const;
