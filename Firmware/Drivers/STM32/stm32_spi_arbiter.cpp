
#include "stm32_spi_arbiter.hpp"
#include "stm32_system.h"
#include <cmsis_os.h>
#include <initializer_list>

bool equals(const SPI_InitTypeDef& lhs, const SPI_InitTypeDef& rhs) {
  return (lhs.Mode == rhs.Mode)
      && (lhs.Direction == rhs.Direction)
      && (lhs.DataSize == rhs.DataSize)
      && (lhs.CLKPolarity == rhs.CLKPolarity)
      && (lhs.CLKPhase == rhs.CLKPhase)
      && (lhs.NSS == rhs.NSS)
      && (lhs.BaudRatePrescaler == rhs.BaudRatePrescaler)
      && (lhs.FirstBit == rhs.FirstBit)
      && (lhs.TIMode == rhs.TIMode)
      && (lhs.CRCCalculation == rhs.CRCCalculation)
      && (lhs.CRCPolynomial == rhs.CRCPolynomial);
}

bool Stm32SpiArbiter::acquire_task(SpiTask* task) {
    return !__atomic_exchange_n(&task->is_in_use, true, __ATOMIC_SEQ_CST);
}

void Stm32SpiArbiter::release_task(SpiTask* task) {
    __atomic_store_n(&task->is_in_use, false, __ATOMIC_RELEASE);
}

bool Stm32SpiArbiter::start(SpiTask& task) {
    if (hspi_->hdmatx->State != HAL_DMA_STATE_READY || hspi_->hdmarx->State != HAL_DMA_STATE_READY) {
        return false;
    }
    if (reinitialize_ || !equals(task.config, hspi_->Init)) {
        reinitialize_ = true;
        if (HAL_SPI_DeInit(hspi_) != HAL_OK) {
            return false;
        }
        hspi_->Init = task.config;
        if (HAL_SPI_Init(hspi_) != HAL_OK) {
            return false;
        }
        __HAL_SPI_ENABLE(hspi_);
        reinitialize_ = false;
    }
    task.ncs_gpio.write(false);
    
    HAL_StatusTypeDef status = HAL_ERROR;

    if (task.tx_buf && task.rx_buf) {
        status = HAL_SPI_TransmitReceive_DMA(hspi_, (uint8_t*)task.tx_buf, task.rx_buf, task.length);
    } else if (task.tx_buf) {
        status = HAL_SPI_Transmit_DMA(hspi_, (uint8_t*)task.tx_buf, task.length);
    } else if (task.rx_buf) {
        status = HAL_SPI_Receive_DMA(hspi_, task.rx_buf, task.length);
    }

    return status == HAL_OK;
}

void Stm32SpiArbiter::transfer_async(SpiTask* task) {
    task->next = nullptr;
    
    CRITICAL_SECTION() {
        SpiTask** tail = &task_list_;
        while (*tail) {
            tail = &(*tail)->next;
        }
        *tail = task;
    }
    service();
}

// TODO: this currently only works when called in a CMSIS thread.
bool Stm32SpiArbiter::transfer(SPI_InitTypeDef config, Stm32Gpio ncs_gpio, const uint8_t* tx_buf, uint8_t* rx_buf, size_t length, uint32_t /*timeout_ms*/) {
    volatile uint8_t result = 0xff;

    SpiTask task = {
        .config = config,
        .ncs_gpio = ncs_gpio,
        .tx_buf = tx_buf,
        .rx_buf = rx_buf,
        .length = length,
        .on_complete = [](void* ctx, bool success) { *(volatile uint8_t*)ctx = success ? 1 : 0; },
        .on_complete_ctx = (void*)&result,
        .is_in_use = false,
        .next = nullptr
    };

    transfer_async(&task);

    while (result == 0xff) {
        osDelay(1); // TODO: honor timeout
    }

    return result;
}

// The HAL can invoke completion and error callbacks from the same DMA IRQ.
// Finish its bookkeeping (including nested TX/RX IRQs) before reusing the bus.
void Stm32SpiArbiter::handle_dma_irq(DMA_HandleTypeDef* stream) {
    CRITICAL_SECTION() {
        ++dma_irq_depth_;
    }
    bool was_busy = stream->State == HAL_DMA_STATE_BUSY;
    HAL_DMA_IRQHandler(stream);
    CRITICAL_SECTION() {
        // In duplex mode this HAL does not register a TX DMA error callback.
        if (active_ && was_busy && stream->ErrorCode != HAL_DMA_ERROR_NONE) {
            result_ = Result::dma_error;
        }
        --dma_irq_depth_;
    }
    service();
}

void Stm32SpiArbiter::on_complete(bool success) {
    CRITICAL_SECTION() {
        if (active_ && result_ != Result::dma_error) {
            result_ = success ? Result::succeeded : Result::dma_error;
        }
    }
    service();
}

void Stm32SpiArbiter::service() {
    CRITICAL_SECTION() {
        if (servicing_ || dma_irq_depth_) {
            return;
        }
        servicing_ = true;
    }

    for (;;) {
        SpiTask* task = nullptr;
        Result result = Result::pending;
        CRITICAL_SECTION() {
            task = task_list_;
            result = result_;
            if (!task || (active_ && result == Result::pending)) {
                servicing_ = false;
                return;
            }
            if (result == Result::dma_error) {
                // The other stream may still own a client buffer. Abort_IT
                // only disables it; the DMA IRQ will wake service on completion.
                CLEAR_BIT(hspi_->Instance->CR2, SPI_CR2_TXDMAEN | SPI_CR2_RXDMAEN);
                reinitialize_ = true;
                for (auto stream : {hspi_->hdmatx, hspi_->hdmarx}) {
                    if (stream->State == HAL_DMA_STATE_BUSY) {
                        HAL_DMA_Abort_IT(stream);
                    }
                }
                if (hspi_->hdmatx->State != HAL_DMA_STATE_READY || hspi_->hdmarx->State != HAL_DMA_STATE_READY) {
                    servicing_ = false;
                    return;
                }
            }
            if (active_) {
                task_list_ = task->next;
                task->next = nullptr;
                active_ = false;
                result_ = Result::pending;
            } else {
                active_ = true;
            }
        }

        if (result == Result::pending) {
            if (!start(*task)) {
                CRITICAL_SECTION() {
                    result_ = Result::rejected;
                }
            }
        } else {
            task->ncs_gpio.write(true);
            // A callback may release and requeue this exact task immediately.
            if (task->on_complete) {
                task->on_complete(task->on_complete_ctx, result == Result::succeeded);
            }
        }
    }
}
