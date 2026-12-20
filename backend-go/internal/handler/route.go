package handler

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"time"

	"llm-tourism/internal/client"
	"llm-tourism/internal/model"
	"llm-tourism/internal/storage"
)

type RouteHandler struct {
	planner *client.PlannerClient
	store   *storage.MemoryStorage
}

func NewRouteHandler(p *client.PlannerClient, s *storage.MemoryStorage) *RouteHandler {
	return &RouteHandler{planner: p, store: s}
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(code)
	_ = json.NewEncoder(w).Encode(v)
}

func (h *RouteHandler) Meta(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 5*time.Second)
	defer cancel()

	meta, err := h.planner.GetMeta(ctx)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	writeJSON(w, http.StatusOK, meta)
}

func (h *RouteHandler) Plan(w http.ResponseWriter, r *http.Request) {
	var req model.PlanRequest
	if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "некорректный JSON"})
		return
	}

	ctx, cancel := context.WithTimeout(r.Context(), 20*time.Second)
	defer cancel()

	resp, err := h.planner.BuildPlan(ctx, req)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}

	if resp.Status == "ok" {
		label := req.Text
		if label == "" && req.Request != nil {
			label = fmt.Sprintf("Форма: %d дн., %d ₽", req.Request.Days, req.Request.BudgetRub)
		}
		h.store.Add(label, resp)
	}

	writeJSON(w, http.StatusOK, resp)
}

func (h *RouteHandler) History(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, h.store.List())
}
