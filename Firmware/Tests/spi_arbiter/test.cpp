#include <functional>
#include <vector>
#include "spi.h"

// Compile the production queue/IRQ implementation against the fake HAL.
#define __STM32_GPIO_HPP
#define __STM32_SYSTEM_H
#include "../../Drivers/STM32/stm32_spi_arbiter.cpp"

static std::function<HAL_StatusTypeDef()> start_dma;
static std::function<void(DMA_HandleTypeDef*)> irq;
static unsigned reinitialized;

HAL_StatusTypeDef HAL_SPI_DeInit(SPI_HandleTypeDef*) { assert(!critical_depth); return HAL_OK; }
HAL_StatusTypeDef HAL_SPI_Init(SPI_HandleTypeDef*) { assert(!critical_depth); ++reinitialized; return HAL_OK; }
HAL_StatusTypeDef HAL_SPI_Transmit_DMA(SPI_HandleTypeDef*, uint8_t*, uint16_t) { return start_dma(); }
HAL_StatusTypeDef HAL_SPI_Receive_DMA(SPI_HandleTypeDef*, uint8_t*, uint16_t) { return start_dma(); }
HAL_StatusTypeDef HAL_SPI_TransmitReceive_DMA(SPI_HandleTypeDef*, uint8_t*, uint8_t*, uint16_t) { return start_dma(); }
void HAL_DMA_IRQHandler(DMA_HandleTypeDef* stream) { assert(!critical_depth); irq(stream); }
HAL_StatusTypeDef HAL_DMA_Abort_IT(DMA_HandleTypeDef* stream) {
    assert(stream->State == HAL_DMA_STATE_BUSY);
    stream->State = HAL_DMA_STATE_ABORT;
    return HAL_OK;
}
void osDelay(unsigned) { assert(false); }

struct Fixture {
    DMA_HandleTypeDef tx{}, rx{};
    SPI_TypeDef registers{};
    SPI_HandleTypeDef spi{{}, &registers, &tx, &rx};
    Stm32SpiArbiter arbiter{&spi};
    struct Transfer {
        Stm32SpiArbiter::SpiTask task{};
        std::function<void(bool)> done;
        uint8_t buf[2]{};
        bool cs_high = true;
        Transfer() {
            task.tx_buf = task.rx_buf = buf;
            task.length = 1;
            task.ncs_gpio.state = &cs_high;
            task.on_complete_ctx = this;
            task.on_complete = [](void* ctx, bool success) {
                auto& t = *static_cast<Transfer*>(ctx);
                assert(!critical_depth && t.cs_high);
                Stm32SpiArbiter::release_task(&t.task);
                t.done(success);
            };
        }
    };
    unsigned starts = 0;
    Fixture() {
        reinitialized = 0;
        start_dma = [this] {
            assert(!critical_depth);
            ++starts;
            return HAL_OK;
        };
    }
    void enqueue(Transfer& t) {
        assert(Stm32SpiArbiter::acquire_task(&t.task));
        arbiter.transfer_async(&t.task);
    }
};

static void rejected_head_and_reused_task() {
    Fixture f;
    Fixture::Transfer a, b;
    std::vector<bool> results;
    a.done = [&](bool ok) {
        results.push_back(ok);
        if (results.size() == 1) f.enqueue(a);
    };
    b.done = [&](bool ok) { results.push_back(ok); };
    start_dma = [&] {
        assert(!critical_depth);
        if (++f.starts == 1) {
            f.enqueue(b);  // A higher priority request arrives during HAL start.
            return HAL_BUSY;
        }
        return HAL_OK;
    };
    f.enqueue(a);
    assert(f.starts == 2 && b.cs_high == false && a.cs_high);
    f.arbiter.on_complete(true);
    assert(f.starts == 3 && !a.cs_high);
    f.arbiter.on_complete(true);
    assert((results == std::vector<bool>{false, true, true}));
    f.arbiter.on_complete(false);  // Spurious callback on idle bus.
    assert(f.starts == 3 && results.size() == 3);
}

static void rejected_successor_is_removed() {
    Fixture f;
    Fixture::Transfer a, b, c;
    std::vector<bool> results;
    a.done = b.done = c.done = [&](bool ok) { results.push_back(ok); };
    start_dma = [&] { return ++f.starts == 2 ? HAL_ERROR : HAL_OK; };
    f.enqueue(a); f.enqueue(b); f.enqueue(c);
    f.arbiter.on_complete(true);
    assert(f.starts == 3 && !c.cs_high);
    f.arbiter.on_complete(true);
    assert((results == std::vector<bool>{true, false, true}));
}

static void dma_error_waits_for_both_streams_and_reinitializes() {
    Fixture f;
    Fixture::Transfer a, b;
    std::vector<bool> results;
    a.done = b.done = [&](bool ok) { results.push_back(ok); };
    f.enqueue(a); f.enqueue(b);
    f.tx.State = f.rx.State = HAL_DMA_STATE_BUSY;
    // Full-duplex TX on this HAL does not call HAL_SPI_ErrorCallback.
    irq = [&](DMA_HandleTypeDef* stream) {
        stream->State = HAL_DMA_STATE_READY;
        stream->ErrorCode = HAL_DMA_ERROR_TE;
    };
    f.arbiter.handle_dma_irq(&f.tx);
    assert(results.empty() && f.starts == 1 && f.rx.State == HAL_DMA_STATE_ABORT);
    irq = [](DMA_HandleTypeDef* stream) { stream->State = HAL_DMA_STATE_READY; };
    f.arbiter.handle_dma_irq(&f.rx);
    assert((results == std::vector<bool>{false}) && reinitialized == 1 && !b.cs_high);
    f.arbiter.on_complete(true);
    assert((results == std::vector<bool>{false, true}));
}

static void combined_and_nested_dma_callbacks_complete_only_one_task() {
    Fixture f;
    Fixture::Transfer a, b;
    std::vector<bool> results;
    a.done = b.done = [&](bool ok) { results.push_back(ok); };
    f.enqueue(a); f.enqueue(b);
    f.tx.State = f.rx.State = HAL_DMA_STATE_BUSY;
    irq = [&](DMA_HandleTypeDef* stream) {
        stream->State = HAL_DMA_STATE_READY;
        if (stream == &f.rx) {
            f.arbiter.on_complete(true);
            f.arbiter.handle_dma_irq(&f.tx);
            assert(results.empty() && f.starts == 1);
            f.arbiter.on_complete(false);
        }
    };
    f.arbiter.handle_dma_irq(&f.rx);
    assert((results == std::vector<bool>{false}) && f.starts == 2);
    f.arbiter.on_complete(true);
    assert((results == std::vector<bool>{false, true}));
}

int main() {
    rejected_head_and_reused_task();
    rejected_successor_is_removed();
    dma_error_waits_for_both_streams_and_reinitializes();
    combined_and_nested_dma_callbacks_complete_only_one_task();
}
