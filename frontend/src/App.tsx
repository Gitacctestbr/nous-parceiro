import { Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "@/components/Layout";
import { CallDetailPage } from "@/pages/CallDetailPage";
import { CallsPage } from "@/pages/CallsPage";
import { ConexaoPage } from "@/pages/ConexaoPage";
import { DashboardPage } from "@/pages/DashboardPage";
import { EditCallPage } from "@/pages/EditCallPage";
import { MacrosPage } from "@/pages/MacrosPage";
import { NewCallPage } from "@/pages/NewCallPage";
import { RetroativaPage } from "@/pages/RetroativaPage";

export default function App() {
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<Navigate to="/calls" replace />} />
        <Route path="/macros" element={<MacrosPage />} />
        <Route path="/funis" element={<Navigate to="/macros" replace />} />
        <Route path="/calls" element={<CallsPage />} />
        <Route path="/calls/nova" element={<NewCallPage />} />
        <Route path="/calls/retroativa" element={<RetroativaPage />} />
        {/* :id/editar ANTES de :id nao e necessario (paths diferentes), mas a
            ordem espelha a leitura: da call pra tela de edicao. */}
        <Route path="/calls/:id/editar" element={<EditCallPage />} />
        <Route path="/calls/:id" element={<CallDetailPage />} />
        <Route path="/conexao" element={<ConexaoPage />} />
        <Route path="/dashboard" element={<DashboardPage />} />
        <Route path="*" element={<div>Página não encontrada</div>} />
      </Routes>
    </Layout>
  );
}
