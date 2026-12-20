package storage

import (
	"sync"
	"time"

	"llm-tourism/internal/model"
)

type HistoryItem struct {
	ID        int                 `json:"id"`
	CreatedAt string              `json:"created_at"`
	Query     string              `json:"query"`
	Response  *model.PlanResponse `json:"response"`
}

type MemoryStorage struct {
	mu     sync.RWMutex
	items  []HistoryItem
	nextID int
}

func NewMemoryStorage() *MemoryStorage {
	return &MemoryStorage{
		items:  make([]HistoryItem, 0, 20),
		nextID: 1,
	}
}

func (s *MemoryStorage) Add(query string, resp *model.PlanResponse) {
	s.mu.Lock()
	defer s.mu.Unlock()

	item := HistoryItem{
		ID:        s.nextID,
		CreatedAt: time.Now().Format("15:04"),
		Query:     query,
		Response:  resp,
	}
	s.nextID++

	s.items = append([]HistoryItem{item}, s.items...)
	if len(s.items) > 15 {
		s.items = s.items[:15]
	}
}

func (s *MemoryStorage) List() []HistoryItem {
	s.mu.RLock()
	defer s.mu.RUnlock()

	res := make([]HistoryItem, len(s.items))
	copy(res, s.items)
	return res
}
