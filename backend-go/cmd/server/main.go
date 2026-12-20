package main

import (
	"context"
	"embed"
	"io/fs"
	"log"
	"net/http"
	"os"
	"os/signal"
	"syscall"
	"time"

	"llm-tourism/internal/client"
	"llm-tourism/internal/handler"
	"llm-tourism/internal/storage"
)

//go:embed all:static
var staticFiles embed.FS

func main() {
	pyURL := os.Getenv("PLANNER_URL")
	if pyURL == "" {
		pyURL = "http://127.0.0.1:8001"
	}
	addr := os.Getenv("ADDR")
	if addr == "" {
		addr = ":8080"
	}

	plannerClient := client.NewPlannerClient(pyURL)
	memStore := storage.NewMemoryStorage()
	routeHandler := handler.NewRouteHandler(plannerClient, memStore)

	subFS, err := fs.Sub(staticFiles, "static")
	if err != nil {
		log.Fatal(err)
	}

	mux := http.NewServeMux()
	mux.Handle("GET /", http.FileServer(http.FS(subFS)))
	mux.HandleFunc("GET /api/meta", routeHandler.Meta)
	mux.HandleFunc("POST /api/plan", routeHandler.Plan)
	mux.HandleFunc("GET /api/history", routeHandler.History)

	srv := &http.Server{
		Addr:         addr,
		Handler:      mux,
		ReadTimeout:  10 * time.Second,
		WriteTimeout: 30 * time.Second,
	}

	go func() {
		log.Printf("Go gateway запущен на http://localhost%s (Python: %s)", addr, pyURL)
		if err := srv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
			log.Fatalf("ошибка сервера: %v", err)
		}
	}()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGINT, syscall.SIGTERM)
	<-stop

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	_ = srv.Shutdown(ctx)
	log.Println("Сервер остановлен")
}
